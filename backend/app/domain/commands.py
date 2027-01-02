"""Unified Creative Command System — M1.

One canonical mutation pathway for every interface. Each change is
validated into a dry-run proposal (human-readable diff, affected IDs,
capability warnings), committed transactionally with optimistic
concurrency and an idempotency key, revisioned, audited, and — where
the change is safely reversible — undoable. Generation-triggering and
file-moving commands enqueue durable jobs only at commit, never at
preview.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.db.models import (
    Asset,
    AssetFile,
    AssetVersion,
    AuditEvent,
    CommandTransaction,
    CreativeCommand,
    GenerationJob,
    MediaProxy,
    Project,
    ProjectRevision,
    PromptDraft,
    Scene,
    SharedAssetLink,
    Shot,
    SpendReservation,
    StorageLocation,
    new_id,
    utcnow,
)
from app.domain import bibles
from app.domain import screenplay as spd
from app.domain import storyboard as sb
# B-3c — shared LoRA resolution (extracted B-1 gate + prompt guard +
# shot-cast helper); the read-only preview resolver lives there too.
from app.domain.lora_resolve import (
    LORA_VRAM_OVERHEAD_BYTES,
    check_loras,
    lora_prompt_guard,
    shot_cast_ids,
)

SUPPORTED_COMMANDS = {
    "prompt.set_text",
    # projects
    "project.rename",
    "project.archive",
    "project.restore",
    "project.update_settings",
    "project.duplicate",
    "project.delete",
    # generation (mock + real local inference since M3)
    "generate.image.mock", "generate.image", "generate.image.persistent",
    "generate.video", "generate.text.cloud", "generate.image.cloud",
    "generate.image.img2img", "generate.image.edit",
    # bibles
    "character.create", "character.update", "character.archive", "character.unarchive", "character.revert",
    "world.create", "world.update", "world.archive", "world.unarchive", "world.revert",
    "location.create", "location.update", "location.archive", "location.unarchive", "location.revert",
    # assets / jobs
    "asset.import", "asset.share", "asset.link", "asset.relink", "assets.verify",
    "asset.waveform",
    # P-3 — governed source-proxy generation + deletion (derived media)
    "asset.proxy.generate", "asset.proxy.delete",
    # C1.5 access bridge — user-driven external dispatch only
    "bridge.prepare", "bridge.launch", "bridge.import",
    "bridge.watch.scan", "bridge.watch.enable", "bridge.watch.disable",
    "bridge.cli.detect",
    # backups
    "backup.export", "backup.import", "backup.restore",
    # C2.0b spend ledger — budget config + explicit reconciliation
    "spend.budget_set", "spend.budget_remove", "spend.reconcile",
    # C2 exit gate — Stage A live-connectivity safety controls
    "cloud.live.enable", "cloud.live.disable",
    "cloud.live.disable_all", "cloud.live.resume",
    # C2 exit gate — Stage B2a single-use DeepSeek validation permit
    "cloud.live.validate_arm", "cloud.live.validate_run",
    "cloud.live.validate_disarm",
    # scenes & storyboard (M2)
    "scene.create", "scene.update", "scene.archive", "scene.unarchive",
    "scene.revert", "scene.duplicate", "scene.move",
    "scene.cast.assign", "scene.cast.update", "scene.cast.remove",
    "shot.create", "shot.update", "shot.archive", "shot.unarchive",
    "shot.revert", "shot.duplicate", "shot.move",
    "shot.cast.assign", "shot.cast.update", "shot.cast.remove",
    # A1 — screenplay + deterministic shot-list scaffold
    "screenplay.create", "screenplay.update", "screenplay.archive",
    "screenplay.unarchive", "screenplay.revert", "screenplay.move",
    "screenplay_scene.create", "screenplay_scene.update",
    "screenplay_scene.delete", "screenplay_scene.move",
    "shotlist.scaffold", "shotlist.sync", "shotlist.undo",
    "shotlist.redo",
    "character.duplicate",
    "entity.assets.link", "entity.assets.unlink",
    "entity.assets.reorder", "entity.assets.update",
    # C4-A — named character reference sets + identity guidance
    "refset.create", "refset.update", "refset.delete",
    # C4-B — shot-scoped image generation (composes existing pipelines)
    "shot.generate",
    # C4-D — shot-scoped video generation (composes generate.video)
    "shot.video",
    # A3 — keyframes: shot-scoped still-image beats + mock generation
    "keyframe.create", "keyframe.update", "keyframe.archive",
    "keyframe.unarchive", "keyframe.revert", "keyframe.compose",
    "keyframe.generate", "keyframe.result", "keyframe.pin",
    # A4 — motion clips: shot-scoped keyframe→video beats + mock video
    "clip.create", "clip.update", "clip.archive", "clip.unarchive",
    "clip.revert", "clip.compose", "clip.generate", "clip.result",
    # A5 — dialogue segments: scene/shot-bound speaker lines + mock audio
    "dialogue.create", "dialogue.update", "dialogue.archive",
    "dialogue.unarchive", "dialogue.revert", "dialogue.generate",
    "dialogue.result", "dialogue.place",
    # A6 — first-cut assembly: deterministic plan → review → apply
    "assembly.plan", "assembly.apply", "assembly.review",
    "assembly.revert",
    # A7 — simulated GPU work + provider-neutral cloud planning
    "sim.gpu.work", "cloud.plan",
    # C5-A — timeline assembly (edit decisions, not rendering)
    "timeline.create", "timeline.update", "timeline.archive",
    "timeline.unarchive", "timeline.revert", "timeline.duplicate",
    "timeline.undo", "timeline.redo",
    "timeline.clip.insert", "timeline.clip.remove",
    "timeline.clip.move", "timeline.clip.trim",
    # N1-A — multitrack lanes + explicit placement
    "timeline.track.add", "timeline.track.update",
    "timeline.track.reorder", "timeline.track.remove",
    "timeline.clip.place",
    # N1-C — frame-accurate split, ripple edits, gap management
    "timeline.clip.split", "timeline.gap.close", "timeline.gap.insert",
    # N2-C — audio gain + track controls
    "timeline.clip.gain",
    # N2-D — fades, crossfades, bounded gain automation
    "timeline.clip.fade", "timeline.clip.automation",
    "timeline.crossfade.set", "timeline.crossfade.clear",
    # N3-A — per-track gain automation (absolute timeline frames)
    "timeline.track.automation",
    # I2 — clip duplication (lane copy with animation state)
    "timeline.clip.duplicate",
    # I3 — governed animation editing (UCC-integrated, I1/I2 semantics)
    "timeline.transform.set", "timeline.transform.reset",
    "timeline.anim.set", "timeline.anim.delete",
    "timeline.anim.move", "timeline.anim.enable",
    "timeline.anim.reset", "timeline.anim.interp",
    "timeline.anim.curve",
    # AVEP-2-I3 — governed advanced keyframe-operation command.
    "timeline.anim.transform",
    "timeline.anim.batch",
    # AVEP-2-I4 — governed preset application + preset library
    # management (project/shared scope; built-ins immutable).
    "timeline.anim.preset_apply",
    "anim.preset.create", "anim.preset.update",
    "anim.preset.duplicate", "anim.preset.favorite",
    "anim.preset.delete",
    # AVEP-3-I1 — governed spatial path library (project entities,
    # own revision trail) + per-clip motion bindings (timeline state).
    "spatial.path.create", "spatial.path.update",
    "spatial.path.duplicate", "spatial.path.delete",
    "timeline.spatial.bind", "timeline.spatial.unbind",
    "timeline.spatial.update",
    # AVEP-3-I2 — durable user spatial-template library (project/shared
    # scope, own revision trail — same class as the preset library).
    "spatial.template.create", "spatial.template.update",
    "spatial.template.duplicate", "spatial.template.delete",
    # AVEP-3-I3 — canonical virtual camera engine: project-entity
    # camera definitions (own revision trail) + timeline-scoped shot
    # activations (timeline state).
    "camera.create", "camera.update", "camera.duplicate",
    "camera.delete", "camera.ops",
    "timeline.camera.assign", "timeline.camera.unassign",
    # AVEP-3-I4 — deterministic camera-follow configurations: project
    # entities bound 1:1 to cameras (own revision trail).
    "camerafollow.create", "camerafollow.update",
    "camerafollow.duplicate", "camerafollow.delete",
    "camerafollow.ops",
    # AVEP-4-I3 — tracking-camera bindings: project entities bound
    # 1:1 to cameras (own revision trail) driving canonical
    # atomic-track/v1 observations.
    "trackcamera.create", "trackcamera.update",
    "trackcamera.duplicate", "trackcamera.delete",
    "trackcamera.ops",
    # AVEP-4-I1 — canonical tracking foundation: project-entity
    # tracked targets on pinned video sources (own revision trail),
    # governed corrections + durable tracking jobs + governed results
    # application.
    "track.create", "track.update", "track.duplicate",
    "track.delete", "track.ops",
    "track.run", "track.retrack", "track.results.apply",
    # AVEP-4-I2 — canonical masking foundation: clip-scoped ordered
    # mask stacks (own revision trail), governed geometry/keyframe/
    # binding edits + bounded atomic batches.
    "mask.create", "mask.update", "mask.duplicate",
    "mask.delete", "mask.reorder", "mask.ops",
    # AVEP-4-I5 — clip-scoped composite/v1 layer state (timeline
    # state: pinned by expected_timeline, undoable, transactional) —
    # blend/lock/enable properties, matte bind/replace/clear,
    # bounded atomic batch, reset-to-inert.
    "timeline.composite.set", "timeline.composite.matte",
    "timeline.composite.ops", "timeline.composite.reset",
    # C5-B — durable FFmpeg render of a pinned EDL
    "timeline.export",
    # P-4 — bounded rendered preview segment (durable job) + governed
    # cache clear (synchronous, derived media only).
    "timeline.preview.render", "timeline.preview.clear",
}

# I3 — animation-editing command → staged op name (anim_store). The
# batch element surface reuses the same operations verbatim.
ANIM_EDIT_COMMANDS = {
    "timeline.transform.set": "transform.set",
    "timeline.transform.reset": "transform.reset",
    "timeline.anim.set": "anim.set",
    "timeline.anim.delete": "anim.delete",
    "timeline.anim.move": "anim.move",
    "timeline.anim.enable": "anim.enable",
    "timeline.anim.reset": "anim.reset",
    "timeline.anim.interp": "anim.interp",
    "timeline.anim.curve": "anim.curve",
    # AVEP-2-I3 — one governed advanced-operation command; the
    # family field selects the transformation.
    "timeline.anim.transform": "anim.transform",
    # AVEP-2-I4 — one governed preset-application command; preset_id
    # selects the library definition.
    "timeline.anim.preset_apply": "anim.preset_apply",
}
ANIM_COMMAND_TYPES = frozenset(ANIM_EDIT_COMMANDS) | {"timeline.anim.batch"}
# AVEP-3-I1 — per-clip spatial-motion binding commands (timeline
# state: pinned by expected_timeline, undoable, transactional).
TIMELINE_SPATIAL_COMMANDS = {
    "timeline.spatial.bind", "timeline.spatial.unbind",
    "timeline.spatial.update"}
# Project-entity spatial path library commands (own revision trail —
# the same class as the anim preset library).
SPATIAL_PATH_COMMANDS = {
    "spatial.path.create", "spatial.path.update",
    "spatial.path.duplicate", "spatial.path.delete"}
# Durable user spatial-template library commands (project entities with
# shared scope — the same class as the anim preset library).
SPATIAL_TEMPLATE_COMMANDS = {
    "spatial.template.create", "spatial.template.update",
    "spatial.template.duplicate", "spatial.template.delete"}
# AVEP-3-I3 — shot-level camera activation commands (timeline state:
# pinned by expected_timeline, undoable, transactional).
TIMELINE_CAMERA_COMMANDS = {
    "timeline.camera.assign", "timeline.camera.unassign"}
# Project-entity camera-definition commands (own revision trail — the
# same class as the spatial path library).
CAMERA_COMMANDS = {
    "camera.create", "camera.update", "camera.duplicate",
    "camera.delete", "camera.ops"}
# AVEP-3-I4 — project-entity camera-follow commands (own revision
# trail — the same class as the camera library).
CAMERAFOLLOW_COMMANDS = {
    "camerafollow.create", "camerafollow.update",
    "camerafollow.duplicate", "camerafollow.delete",
    "camerafollow.ops"}
# AVEP-4-I1 — project-entity tracking commands (own revision trail —
# the same class as the camera/follow libraries; the op list inside
# track.ops is the bounded transactional batch for multi-correction,
# enable and mark edits).
TRACK_COMMANDS = {
    "track.create", "track.update", "track.duplicate",
    "track.delete", "track.ops",
    "track.run", "track.retrack", "track.results.apply"}
# AVEP-4-I2 — clip-entity mask commands (own revision trail; mask.ops
# is the bounded transactional batch for geometry/keyframe/binding/
# property corrections).
MASK_COMMANDS = {
    "mask.create", "mask.update", "mask.duplicate",
    "mask.delete", "mask.reorder", "mask.ops"}
# AVEP-4-I3 — project-entity tracking-camera binding commands (own
# revision trail — the same class as the camera-follow library;
# trackcamera.ops is the bounded transactional batch for spec
# corrections).
TRACKCAMERA_COMMANDS = {
    "trackcamera.create", "trackcamera.update",
    "trackcamera.duplicate", "trackcamera.delete",
    "trackcamera.ops"}
# AVEP-4-I5 — clip-scoped compositing commands (timeline state:
# pinned by expected_timeline, undoable, transactional — the same
# class as TIMELINE_SPATIAL_COMMANDS).
TIMELINE_COMPOSITE_COMMANDS = {
    "timeline.composite.set", "timeline.composite.matte",
    "timeline.composite.ops", "timeline.composite.reset"}
GENERATION_COMMANDS = {"generate.image.mock", "generate.image",
                       "generate.image.persistent", "generate.video",
                       "generate.text.cloud", "generate.image.cloud",
                       "generate.image.img2img", "generate.image.edit",
                       # C4-B — shot-scoped composition of the same
                       # simulated image pipelines (img2img when a
                       # source is bound, else cloud text-to-image).
                       "shot.generate",
                       # C4-D — shot-scoped composition of generate.video
                       # (local installed video models, i2v optional).
                       "shot.video",
                       # A3 — keyframe mock generation (durable job).
                       "keyframe.generate",
                       # A4 — motion-clip mock video generation.
                       "clip.generate",
                       # A5 — dialogue mock audio generation.
                       "dialogue.generate",
                       # A7 — simulated GPU work (durable gen-lane job).
                       "sim.gpu.work",
                       # C5-B — timeline export launches a durable job.
                       "timeline.export"}

# Commands whose commit transaction must begin BEGIN IMMEDIATE — they
# check-then-act on financial state, so the budget-check SELECT must
# run after the write lock is held (scoped; see api/routers.py
# _spend_isolation). Everything else stays deferred.
SPEND_GUARDED_COMMANDS = {
    "generate.text.cloud", "generate.image.cloud",
    "generate.image.img2img", "generate.image.edit", "shot.generate",
    "spend.budget_set", "spend.budget_remove", "spend.reconcile",
    # live-gate mutations check-then-act on budgets + gate state
    "cloud.live.enable", "cloud.live.disable",
    "cloud.live.disable_all", "cloud.live.resume",
    # B2a permit arm/run — check-then-act on permit + financial state
    "cloud.live.validate_arm", "cloud.live.validate_run",
    "cloud.live.validate_disarm",
    # A7 — plan approval checks budget state before recording
    "cloud.plan",
    # project.delete checks for unresolved spend holds — the check must
    # hold the write lock or a concurrent admission could slip an open
    # reservation between check and delete (unreconcilable hold left
    # counting against global budgets forever).
    "project.delete",
}

# U-5d-0 — exact model-execution binding engages ONLY through trusted
# internal invocation (a keyword on commit/preview, never payload JSON).
# Any client attempt to supply binding internals to a generation
# command refuses — a public JSON flag is NOT an authorization
# mechanism (D1).
EXECBIND_COMMANDS = frozenset({
    "generate.image", "generate.image.persistent", "generate.video"})
EXECBIND_CLIENT_KEYS = frozenset({
    "execution_binding", "expected_binding", "binding_required",
    "execbind", "execbind_expected", "internal_execbind",
    "install_id", "expected_sha256", "member_sha256",
    "binding_version", "binding_marker", "trusted_internal",
    "internal_invocation"})

# Commands that enqueue durable jobs (visible progress, restart-safe).
JOB_COMMANDS = {
    "generate.image.mock": "mock.image",
    "generate.image": "gen.image.sdcpp",
    "generate.image.persistent": "gen.image.sdcpp-server",
    "generate.video": "gen.video.sdcpp",
    # Default cloud-text adapter — generate.text.cloud resolves per
    # provider_key (REST contract impls route to cloud.text.rest).
    "generate.text.cloud": "cloud.text.mock",
    # C3-A — cloud image contract adapter; per-provider contract
    # coverage is checked at commit (only implemented contracts run).
    "generate.image.cloud": "cloud.image.sim",
    # C3-D2 — simulated image-to-image on documented edits contracts;
    # routed through its own adapter id so contract coverage and mode
    # are negotiated per provider/model, never from catalog flags alone.
    "generate.image.img2img": "cloud.image.img2img.sim",
    # C3-D3 — simulated inpaint/outpaint on documented contracts.
    "generate.image.edit": "cloud.image.edit.sim",
    # C4-B — maps to the base sim adapter; the composed request
    # overrides to img2img when a source image is bound.
    "shot.generate": "cloud.image.sim",
    # C4-D — local installed video models; the composed request is
    # exactly generate.video's shape plus shot provenance.
    "shot.video": "gen.video.sdcpp",
    # A3 — deterministic mock only; no inference. The request carries
    # keyframe provenance; the adapter's apply_command lands the result.
    "keyframe.generate": "mock.image",
    # A4 — deterministic mock video only; clip.result lands the asset.
    "clip.generate": "mock.video",
    # A5 — deterministic mock audio only; dialogue.result lands it.
    "dialogue.generate": "mock.audio",
    # A7 — deterministic simulated GPU work; scheduler test double.
    "sim.gpu.work": "mock.gpu.sim",
    "asset.import": "ops.asset.import",
    "bridge.import": "ops.asset.import",
    "asset.relink": "ops.asset.relink",
    "assets.verify": "ops.assets.verify",
    "asset.waveform": "ops.asset.waveform",
    "asset.proxy.generate": "ops.asset.proxy",
    "backup.export": "ops.backup.export",
    "backup.import": "ops.backup.import",
    "backup.restore": "ops.backup.restore",
    # C5-B — local supervised-ffmpeg timeline render.
    "timeline.export": "ops.timeline.export",
    # P-4 — preview-lane rendered segment (i5render/v1 bounded window).
    "timeline.preview.render": "ops.preview.render",
    # AVEP-4-I1 — dedicated track-lane automatic tracking jobs.
    "track.run": "ops.track.run",
    "track.retrack": "ops.track.run",
}

# Commands that can be safely undone (jobs/compute can never be unspent).
UNDOABLE = {
    "prompt.set_text", "project.rename", "project.update_settings",
    "character.update", "world.update", "location.update",
    "character.archive", "character.unarchive",
    "world.archive", "world.unarchive",
    "location.archive", "location.unarchive",
    # scenes & storyboard — structural moves and cast state are reversible
    "scene.update", "scene.archive", "scene.unarchive", "scene.move",
    "scene.cast.assign", "scene.cast.update", "scene.cast.remove",
    "shot.update", "shot.archive", "shot.unarchive", "shot.move",
    "shot.cast.assign", "shot.cast.update", "shot.cast.remove",
    # A3 — keyframe mutations reverse from their before-snapshots;
    # create/generate are not undoable (same rule as shots).
    "keyframe.update", "keyframe.archive", "keyframe.unarchive",
    "keyframe.compose", "keyframe.result", "keyframe.pin",
    # A4 — motion-clip mutations reverse from before-snapshots;
    # create/generate are not undoable (same rule as keyframes).
    "clip.update", "clip.archive", "clip.unarchive",
    "clip.compose", "clip.result",
    # A5 — dialogue mutations reverse from before-snapshots;
    # create/generate are not undoable (same rule).
    "dialogue.update", "dialogue.archive", "dialogue.unarchive",
    "dialogue.result",
    # A6 — plan/review reverse from before-snapshots; apply rides the
    # timeline undo stack (one collapsed step), like dialogue.place.
    "assembly.plan", "assembly.review",
    "entity.assets.link", "entity.assets.unlink",
    "entity.assets.reorder", "entity.assets.update",
    "refset.create", "refset.update", "refset.delete",
    # AVEP-4-I1 — track mutations reverse from bounded before-
    # snapshots of the affected observation rows; run/retrack (jobs)
    # and create/duplicate/delete are not undoable (accepted compute
    # cannot be unspent; identity lifecycle is irreversible — same
    # rule as keyframes and cameras).
    "track.update", "track.ops", "track.results.apply",
    # AVEP-4-I2 — mask doc edits reverse from bounded before-
    # snapshots; create/duplicate/delete are identity lifecycle and
    # stay irreversible (same contract family as tracking).
    "mask.update", "mask.ops", "mask.reorder",
    # AVEP-4-I3 — tracking-camera binding edits reverse from bounded
    # before-snapshots; create/duplicate/delete are identity
    # lifecycle (same rule as the camera/follow libraries).
    "trackcamera.update", "trackcamera.ops",
}

# Entity commands whose undone state can be canonically re-applied.
# AVEP-4-I2 — mask doc edits carry both bounded snapshots in the
# command audit (before/after), so an undone commit restores the
# after-state exactly. Other entity families have no canonical redo —
# the established journal transition is committed -> undone only.
# AVEP-4-I3 — tracking-camera spec edits carry the same bounded
# before/after snapshots.
REDOABLE = {"mask.update", "mask.ops", "mask.reorder",
            "trackcamera.update", "trackcamera.ops"}

PROJECT_FORMAT_FIELDS = ("kind", "aspect_ratio", "width", "height", "fps_num", "fps_den", "style")
# Direct project columns writable via project.update_settings (beyond formats).
PROJECT_SETTING_FIELDS = PROJECT_FORMAT_FIELDS + ("storage_location_id", "backup_dir")
ENTITY_OPS = ("create", "update", "archive", "unarchive", "revert")


class CommandError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _entity_parts(command_type: str) -> tuple[str, str] | None:
    t, _, op = command_type.partition(".")
    if t in ("character", "world", "location") and op in ENTITY_OPS:
        return t, op
    return None


def _summary(command_type: str, payload: dict) -> str:
    if command_type == "prompt.set_text":
        return f"Update prompt draft ({len((payload.get('text') or '').strip())} chars)"
    if command_type == "project.rename":
        return f"Rename project to '{payload.get('name', '')}'"
    if command_type == "project.archive":
        return "Archive project"
    if command_type == "project.restore":
        return "Restore project"
    if command_type == "project.update_settings":
        keys = ", ".join(sorted(k for k in payload if k in PROJECT_FORMAT_FIELDS or k == "settings"))
        return f"Update project settings ({keys})"
    if command_type == "project.duplicate":
        return f"Duplicate project as '{payload.get('name', '')}'"
    if command_type == "project.delete":
        return "Delete project permanently"
    if command_type == "generate.image.mock":
        return f"Generate image via mock adapter — '{(payload.get('prompt') or '')[:60]}'"
    if command_type == "generate.image":
        return f"Generate image ({payload.get('model_key', '?')}) — '{(payload.get('prompt') or '')[:60]}'"
    if command_type == "generate.image.persistent":
        return f"Generate image via persistent worker ({payload.get('model_key', '?')}) — '{(payload.get('prompt') or '')[:60]}'"
    if command_type == "generate.video":
        return f"Generate video ({payload.get('model_key', '?')}) — '{(payload.get('prompt') or '')[:60]}'"
    if command_type == "shot.video":
        return f"Generate video for shot — '{(payload.get('motion_prompt') or '')[:60]}'"
    if command_type == "generate.text.cloud":
        return (f"Simulate cloud text job for {payload.get('provider_key', '?')} "
                f"— '{(payload.get('prompt') or '')[:60]}'")
    if command_type == "generate.image.cloud":
        return (f"Simulate cloud image job for {payload.get('provider_key', '?')} "
                f"— '{(payload.get('prompt') or '')[:60]}'")
    if command_type == "generate.image.img2img":
        return (f"Simulate image-to-image edit via {payload.get('provider_key', '?')} "
                f"— '{(payload.get('prompt') or '')[:60]}'")
    if command_type == "generate.image.edit":
        return (f"Simulate {payload.get('operation', 'image edit')} via "
                f"{payload.get('provider_key', '?')} "
                f"— '{(payload.get('prompt') or '')[:60]}'")
    if command_type == "asset.import":
        return f"Import file '{payload.get('source_path', '')}'"
    if command_type == "bridge.prepare":
        return f"Prepare prompt for {payload.get('provider_key', '?')} — you paste it yourself"
    if command_type == "bridge.launch":
        return f"Open the documented {payload.get('provider_key', '?')} site"
    if command_type == "bridge.import":
        return f"Import user-provided file tagged from {payload.get('provider_key', '?')}"
    if command_type == "asset.share":
        return "Share asset to the shared library"
    if command_type == "asset.link":
        return f"Link shared asset into project ({payload.get('mode', 'link')})"
    if command_type == "asset.relink":
        return "Relink asset to a file on disk"
    if command_type == "assets.verify":
        return "Verify asset files on disk"
    if command_type == "asset.waveform":
        return "Build waveform envelope for an audio asset"
    if command_type == "asset.proxy.generate":
        return (f"Generate a {(payload.get('profile') or 'p720')} "
                "preview proxy for a video asset")
    if command_type == "asset.proxy.delete":
        return "Delete derived preview proxies"
    if command_type == "timeline.preview.render":
        return (f"Render a {(payload.get('profile') or 'p720')} "
                "preview segment of this timeline")
    if command_type == "timeline.preview.clear":
        return "Clear rendered preview segments"
    if command_type == "backup.export":
        return f"{payload.get('kind', 'backup').capitalize()} project to .atomicpkg"
    if command_type == "backup.import":
        return f"Import package '{payload.get('package_path', '')}'"
    if command_type == "backup.restore":
        return "Restore project from a backup run"
    if command_type == "spend.budget_set":
        return (f"Set {payload.get('target', 'project')} "
                f"{payload.get('scope', '?')} spend budget to "
                f"${payload.get('limit_usd', '?')}")
    if command_type == "spend.budget_remove":
        return (f"Remove {payload.get('target', 'project')} "
                f"{payload.get('scope', '?')} spend budget")
    if command_type == "spend.reconcile":
        return (f"Reconcile remote spend for job "
                f"{(payload.get('job_id') or '')[:8]} — "
                f"{payload.get('outcome', '?')}")
    if command_type == "cloud.live.enable":
        return (f"Enable live lane for {payload.get('provider_key', '?')} / "
                f"{payload.get('model_id', '?')} (Stage A — no dispatch)")
    if command_type == "cloud.live.disable":
        return f"Disable live lane for {payload.get('provider_key', '?')}"
    if command_type == "cloud.live.disable_all":
        return "Disable ALL live execution (kill switch)"
    if command_type == "cloud.live.resume":
        return "Lift the global live kill switch"
    if command_type == "cloud.live.validate_arm":
        return ("Arm the single-use DeepSeek validation permit "
                "(B2a — one request, audited, consumed on dispatch)")
    if command_type == "cloud.live.validate_run":
        return "Run the armed DeepSeek validation request"
    if command_type == "cloud.live.validate_disarm":
        return ("Void the armed DeepSeek validation permit "
                "(de-authorizing only — grants no execution authority)")
    if command_type.startswith("scene."):
        if command_type == "scene.create":
            return f"Create scene '{payload.get('title', '')}'"
        if command_type == "scene.duplicate":
            return "Duplicate scene (with its shots and cast)"
        if command_type == "scene.move":
            return f"Move scene to position {(payload.get('to_index') or 0) + 1}"
        if command_type == "scene.revert":
            return f"Revert scene to revision {payload.get('to_revision')}"
        if command_type.startswith("scene.cast."):
            op = command_type.rsplit(".", 1)[1]
            return f"{op.capitalize()} character in scene cast"
        return f"{command_type.split('.', 1)[1].capitalize()} scene"
    if command_type == "anim.preset.create":
        return f"Create animation preset '{payload.get('name', '')}'"
    if command_type == "anim.preset.update":
        return "Update animation preset metadata"
    if command_type == "anim.preset.duplicate":
        return "Duplicate animation preset into the library"
    if command_type == "anim.preset.favorite":
        return ("Favorite animation preset"
                if payload.get("favorite") else
                "Unfavorite animation preset")
    if command_type == "anim.preset.delete":
        return "Delete animation preset from the library"
    if command_type == "spatial.path.create":
        return f"Create spatial path '{payload.get('name', '')}'"
    if command_type == "spatial.path.update":
        return "Update spatial path"
    if command_type == "spatial.path.duplicate":
        return "Duplicate spatial path"
    if command_type == "spatial.path.delete":
        return "Delete spatial path"
    if command_type == "spatial.template.create":
        return f"Save spatial template '{payload.get('name', '')}'"
    if command_type == "spatial.template.update":
        return "Update spatial template"
    if command_type == "spatial.template.duplicate":
        return "Duplicate spatial template into the library"
    if command_type == "spatial.template.delete":
        return "Delete spatial template from the library"
    if command_type.startswith("shot."):
        if command_type == "shot.create":
            return f"Create shot '{payload.get('title') or payload.get('shot_type', 'medium')}'"
        if command_type == "shot.duplicate":
            return "Duplicate shot (with its cast)"
        if command_type == "shot.move":
            return f"Move shot to position {(payload.get('to_index') or 0) + 1}"
        if command_type == "shot.revert":
            return f"Revert shot to revision {payload.get('to_revision')}"
        if command_type.startswith("shot.cast."):
            op = command_type.rsplit(".", 1)[1]
            return f"{op.capitalize()} character in shot cast"
        return f"{command_type.split('.', 1)[1].capitalize()} shot"
    if command_type == "shot.generate":
        return "Generate image for shot (simulated)"
    if command_type == "keyframe.compose":
        return "Draft continuity-aware keyframe prompt"
    if command_type == "keyframe.generate":
        return "Generate keyframe image (mock — no inference)"
    if command_type == "keyframe.result":
        return "Attach generated keyframe result"
    if command_type == "keyframe.pin":
        return "Pin keyframe result as shot thumbnail"
    if command_type.startswith("keyframe."):
        op = command_type.split(".", 1)[1]
        return f"{op.capitalize()} keyframe"
    if command_type == "clip.compose":
        return "Draft motion-aware clip prompt"
    if command_type == "clip.generate":
        return "Generate motion clip video (mock — no inference)"
    if command_type == "clip.result":
        return "Attach generated motion clip result"
    if command_type.startswith("clip."):
        op = command_type.split(".", 1)[1]
        return f"{op.capitalize()} motion clip"
    if command_type == "dialogue.generate":
        return "Generate dialogue audio (mock — simulated tones)"
    if command_type == "dialogue.result":
        return "Attach generated dialogue result"
    if command_type == "dialogue.place":
        return f"Place dialogue audio at frame {payload.get('start_frames', 0)}"
    if command_type.startswith("dialogue."):
        op = command_type.split(".", 1)[1]
        return f"{op.capitalize()} dialogue segment"
    if command_type == "assembly.plan":
        return f"Compute first-cut plan for '{payload.get('name') or 'First cut'}'"
    if command_type == "assembly.apply":
        return ("Apply first-cut assembly"
                + (" (replace conflicting edits)"
                   if payload.get("resolve_conflicts") == "replace" else ""))
    if command_type == "assembly.review":
        return f"Review assembly items ({payload.get('status', 'pending')})"
    if command_type == "assembly.revert":
        return f"Revert assembly plan to revision {payload.get('to_revision')}"
    if command_type == "sim.gpu.work":
        dev = payload.get("device", "auto")
        return (f"Simulated GPU work on {dev}"
                + (f" (~{int(payload['est_vram_bytes']) // 2**30} GiB)"
                   if payload.get("est_vram_bytes") else ""))
    if command_type == "cloud.plan":
        return (f"Plan cloud job for {payload.get('provider_key', '?')} / "
                f"{payload.get('task', '?')}")
    if command_type.startswith("screenplay."):
        if command_type == "screenplay.create":
            return f"Create screenplay '{payload.get('title', '')}'"
        if command_type == "screenplay.revert":
            return f"Revert screenplay to revision {payload.get('to_revision')}"
        if command_type == "screenplay.move":
            return f"Move screenplay to position {(payload.get('to_index') or 0) + 1}"
        return f"{command_type.split('.', 1)[1].capitalize()} screenplay"
    if command_type.startswith("screenplay_scene."):
        if command_type == "screenplay_scene.create":
            return f"Add screenplay scene '{(payload.get('heading') or '')[:60]}'"
        if command_type == "screenplay_scene.move":
            return f"Move screenplay scene to position {(payload.get('to_index') or 0) + 1}"
        return f"{command_type.split('.', 1)[1].capitalize()} screenplay scene"
    if command_type == "shotlist.scaffold":
        return "Generate deterministic shot-list scaffold"
    if command_type == "shotlist.sync":
        return "Synchronize shot list with screenplay"
    if command_type == "shotlist.undo":
        return "Undo shot-list apply"
    if command_type == "shotlist.redo":
        return "Redo shot-list apply"
    if command_type == "character.duplicate":
        return "Duplicate character (with its linked assets)"
    if command_type == "entity.assets.link":
        return f"Link asset to {payload.get('entity_type', 'entity')} ({payload.get('role', 'reference')})"
    if command_type == "entity.assets.unlink":
        return "Unlink asset from entity"
    if command_type.startswith("refset."):
        op = command_type.rsplit(".", 1)[1]
        if op == "create":
            return f"Create reference set '{payload.get('name', '')}'"
        return f"{op.capitalize()} reference set"
    if command_type.startswith("timeline."):
        if command_type == "timeline.create":
            return f"Create timeline '{payload.get('name', '')}'"
        if command_type == "timeline.revert":
            return f"Revert timeline to revision {payload.get('to_revision')}"
        if command_type in ("timeline.undo", "timeline.redo"):
            return ("Undo last timeline edit" if command_type == "timeline.undo"
                    else "Redo last undone edit")
        if command_type == "timeline.duplicate":
            return "Duplicate timeline (with its clips)"
        if command_type.startswith("timeline.clip."):
            op = command_type.rsplit(".", 1)[1]
            if op == "insert":
                return "Add clip to timeline"
            if op == "place":
                return f"Place clip at frame {payload.get('start_frames', 0)}"
            if op == "move":
                return f"Move clip to position {(payload.get('to_index') or 0) + 1}"
            return f"{op.capitalize()} clip"
        if command_type.startswith("timeline.track."):
            op = command_type.rsplit(".", 1)[1]
            if op == "add":
                return f"Add {payload.get('kind', 'video')} track"
            if op == "automation":
                return "Set track automation"
            return f"{op.capitalize()} track"
        # I3 — animation/transform editing
        if command_type == "timeline.transform.set":
            return "Set static transform on clip"
        if command_type == "timeline.transform.reset":
            return "Reset static transform on clip"
        if command_type == "timeline.anim.batch":
            return (f"Apply {len(payload.get('operations') or [])} "
                    "animation edits atomically")
        if command_type.startswith("timeline.anim."):
            op = command_type.rsplit(".", 1)[1]
            if op == "interp":
                return "Set animation interpolation"
            if op == "curve":
                return "Edit animation curve tangents"
            if op == "enable":
                return ("Enable" if payload.get("enabled", True)
                        else "Disable") + " animation channel"
            if op == "reset":
                return "Reset animation channel"
            if op == "transform":
                fam = payload.get("family")
                return ((str(fam).capitalize() + " animation keyframes")
                        if fam else "Transform animation keyframes")
            return f"{op.capitalize()} animation keyframe"
        # AVEP-3-I1 — spatial motion bindings
        if command_type == "timeline.spatial.bind":
            return "Bind clip to spatial path"
        if command_type == "timeline.spatial.unbind":
            return "Remove spatial binding from clip"
        if command_type == "timeline.spatial.update":
            return (f"Apply {len(payload.get('operations') or [])} "
                    "spatial binding edits")
        # AVEP-3-I3 — camera shot activation
        if command_type == "timeline.camera.assign":
            return ("Assign camera to shot" if payload.get("shot_id")
                    else "Assign timeline fallback camera")
        if command_type == "timeline.camera.unassign":
            return ("Remove shot camera" if payload.get("shot_id")
                    else "Remove timeline fallback camera")
        return f"{command_type.split('.', 1)[1].capitalize()} timeline"
    parts = _entity_parts(command_type)
    if parts:
        etype, op = parts
        if op == "create":
            return f"Create {etype} '{payload.get('name', '')}'"
        if op == "revert":
            return f"Revert {etype} to revision {payload.get('to_revision')}"
        return f"{op.capitalize()} {etype}"
    if command_type.startswith("camera."):
        # AVEP-3-I3 — camera entity mutations
        op = command_type.rsplit(".", 1)[1]
        if op == "create":
            return f"Create camera '{payload.get('name', '')}'"
        if op == "ops":
            return (f"Apply {len(payload.get('operations') or [])} "
                    "camera edits")
        return f"{op.capitalize()} camera"
    if command_type.startswith("camerafollow."):
        # AVEP-3-I4 — camera-follow entity mutations
        op = command_type.rsplit(".", 1)[1]
        if op == "ops":
            return (f"Apply {len(payload.get('operations') or [])} "
                    "follow edits")
        return f"{op.capitalize()} camera follow"
    if command_type.startswith("trackcamera."):
        # AVEP-4-I3 — tracking-camera binding entity mutations
        op = command_type.rsplit(".", 1)[1]
        if op == "ops":
            return (f"Apply {len(payload.get('operations') or [])} "
                    "tracking-camera edits")
        return f"{op.capitalize()} tracking camera"
    if command_type.startswith("track."):
        # AVEP-4-I1 — tracking entity mutations
        op = command_type.split(".", 1)[1]
        if op == "ops":
            return (f"Apply {len(payload.get('operations') or [])} "
                    "track edits")
        if op == "run":
            return "Run automatic tracking"
        if op == "retrack":
            return "Re-track a bounded interval"
        if op == "results.apply":
            return "Apply tracking results"
        return f"{op.replace('.', ' ').capitalize()} track"
    if command_type.startswith("mask."):
        # AVEP-4-I2 — masking entity mutations
        op = command_type.split(".", 1)[1]
        if op == "ops":
            return (f"Apply {len(payload.get('operations') or [])} "
                    "mask edits")
        if op == "reorder":
            return "Reorder the mask stack"
        return f"{op.replace('.', ' ').capitalize()} mask"
    return command_type


def _validate_refset_seed(seed) -> None:
    """Optional pinned seed — integer ≥ 0, or None to clear. Guidance
    only; never marketed as an identity guarantee."""
    if seed is None:
        return
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise CommandError(422, "seed must be a non-negative integer or null")


def _refset_refs(session: Session, project: Project, payload: dict) -> tuple:
    """C4-A — resolve reference_set_id to (rs, entries, weights).

    ``entries`` is the ordered fingerprint a preview publishes and a
    commit re-verifies — asset_id, link weight, and the CURRENT content
    hash of each member — so membership, ordering, weight, and
    underlying-content changes all invalidate a stale approval.
    ``weights`` is the explicit provider-facing list: if ANY member
    carries a weight, the whole list is explicit (missing members
    default to 1.0) so provider weight semantics stay aligned; if none
    do, weights is []."""
    rs = sb.get_refset(session, payload.get("reference_set_id") or "",
                       project.id)
    members = sb.set_members(session, rs.id, project.id)
    entries = []
    for l in members:
        a = session.get(Asset, l.asset_id)
        if a is None or a.project_id != project.id:
            raise CommandError(404, "reference image asset not found "
                                    "in project")
        if a.kind != "image":
            raise CommandError(422, "reference asset must be an image")
        entries.append({"asset_id": l.asset_id, "weight": l.weight,
                        "sha256": a.sha256})
    if any(l.weight is not None for l in members):
        weights = [l.weight if l.weight is not None else 1.0
                   for l in members]
    else:
        weights = []
    return rs, entries, weights


def _check_shot_bindings(session: Session, project: Project, shot,
                         payload: dict, *, cast_known: bool) -> None:
    """C4-B — validate reference_set_id / source_asset_id bindings on
    shot.create/shot.update. The set's character must be in the shot's
    effective cast whenever that cast is non-empty; empty cast stays
    permissive (beginner flow — nothing to contradict)."""
    if "reference_set_id" in payload and payload["reference_set_id"] is not None:
        try:
            rs = sb.get_refset(session, payload["reference_set_id"],
                               project.id)
        except KeyError:
            raise CommandError(
                404, "reference set not found in this project") from None
        if cast_known:
            cast = shot_cast_ids(session, shot)
            if cast and rs.character_id not in cast:
                raise CommandError(
                    422, "reference set's character is not in this "
                         "shot's cast")
    if "source_asset_id" in payload and payload["source_asset_id"] is not None:
        a = session.get(Asset, payload["source_asset_id"])
        if a is None or a.project_id != project.id:
            raise CommandError(404, "source asset not found in this project")
        if a.kind != "image":
            raise CommandError(422, "shot source asset must be an image")


def _compose_shot_generate(session: Session, project: Project,
                           payload: dict) -> tuple:
    """C4-B — resolve a shot.generate call into the equivalent existing
    image command + effective payload. Returns (shot, inner_type,
    composed). Composition is server-side only: bindings come from the
    shot row, never the client."""
    target = payload.get("execution_target") or "cloud"
    if target not in ("cloud", "local"):
        raise CommandError(
            422, "shot.generate execution_target must be 'cloud' or "
                 "'local' — real local inference must be explicitly "
                 "selected")
    try:
        shot = sb.get_shot(session, payload.get("shot_id") or "", project.id)
    except KeyError:
        raise CommandError(404, "shot not found in this project") from None
    if shot.status != "active":
        raise CommandError(422, "cannot generate from an archived shot")
    # Payload may explicitly override the bound set; otherwise use the
    # shot's binding. A deleted/archived set resolves nowhere — 404.
    rs_id = payload.get("reference_set_id") or shot.reference_set_id
    char_id = None
    if rs_id:
        try:
            rs = sb.get_refset(session, rs_id, project.id)
        except KeyError:
            raise CommandError(
                404, "reference set not found in this project") from None
        # Generate-time is STRICT, unlike bind-time: a bound set whose
        # character was removed from the effective cast (own ∪ scene
        # inherited) must refuse — never fall back to unrelated refs.
        cast = shot_cast_ids(session, shot)
        if rs.character_id not in cast:
            raise CommandError(
                422, "reference set's character is not in this shot's "
                     "cast")
        char_id = rs.character_id
    src = payload.get("source_asset_id") or shot.source_asset_id
    prompt = (payload.get("prompt") or shot.prompt or "").strip()
    if not prompt:
        raise CommandError(
            422, "shot has no prompt — write one or pass prompt")
    # C5-C — deterministic prompt composition. The user text stays
    # verbatim; scene/location/camera/cast/continuity context appends
    # under the model's prompt budget. compose_prompt=False opts out —
    # the provider then receives exactly the user-authored text.
    comp = None
    if payload.get("compose_prompt", True):
        from app.domain import prompt_compose
        comp = prompt_compose.compose_shot_prompt(
            session, project, shot, user_prompt=prompt,
            refset=rs if rs_id else None,
            model_max_chars=_model_prompt_budget(payload))
        expected_prompt = payload.get("expected_prompt")
        if expected_prompt is not None and \
                expected_prompt != comp["prompt_sha256"]:
            raise CommandError(
                422, "prompt context changed since preview — "
                     "re-preview shot.generate")
        # The local img2img path's text encoder truncates user text
        # beyond its context window with no declared hard cap — refuse
        # oversized user text rather than silently losing it. Cloud
        # image keeps its own real 8000-char cap in _validate, so its
        # budget stays advisory (warning only).
        if comp["user_over_budget"] and src:
            raise CommandError(
                422, f"prompt is {comp['budget']['user']} characters — "
                     f"over this model's {comp['budget']['limit']}-char "
                     "budget. Shorten the prompt or disable context "
                     "composition (compose_prompt=false).")
    if target == "local":
        # G2-A — explicit local routing onto the real sd.cpp adapters.
        # A bound source image means img2img: the local init-image
        # contract is not verified on the pinned runtime, so it refuses
        # rather than silently falling back to the simulated path.
        if src:
            raise CommandError(
                422, "local image-to-image is not verified on the "
                     "pinned runtime — source-asset generation stays "
                     "on the simulated path for now")
        local_adapter = payload.get("local_adapter") or "sdcpp-server"
        if local_adapter not in ("sdcpp-server", "sdcpp"):
            raise CommandError(
                422, "local_adapter must be 'sdcpp-server' (persistent "
                     "worker) or 'sdcpp' (subprocess)")
        local_adapter_id = ("gen.image.sdcpp-server"
                            if local_adapter == "sdcpp-server"
                            else "gen.image.sdcpp")
        inner = ("generate.image.persistent"
                 if local_adapter == "sdcpp-server" else "generate.image")
        _check_generation(session, project, {
            "prompt": comp["prompt"] if comp else prompt,
            "model_key": payload.get("model_key"),
            "device": payload.get("device", "auto"),
            "shot_id": shot.id,
            "scene_id": shot.scene_id,
        }, local_adapter_id)
        from app.domain import model_catalog as _mc
        loras = check_loras(session, project, payload.get("loras"),
                             _mc.get(payload.get("model_key") or ""),
                             shot=shot)
        if loras and local_adapter != "sdcpp":
            raise CommandError(
                422, "LoRA adapters are supported on the 'sdcpp' "
                     "subprocess adapter only — persistent-server LoRA "
                     "is deferred")
        lora_prompt_guard(
            comp["prompt"] if comp else prompt,
            payload.get("negative_prompt") or "")
        composed = {
            "model_key": payload.get("model_key"),
            "prompt": comp["prompt"] if comp else prompt,
            "negative_prompt": payload.get("negative_prompt"),
            "execution_target": "local",
            "local_adapter_id": local_adapter_id,
            "seed": payload.get("seed"),
            "device": payload.get("device", "auto"),
            "runtime_flavor": payload.get("runtime_flavor"),
            "residency_mode": payload.get("residency_mode"),
            "memory_risk_acknowledged":
                bool(payload.get("memory_risk_acknowledged")),
            "scene_id": shot.scene_id,
            "shot_id": shot.id,
            "character_id": char_id or payload.get("character_id"),
            "location_id": shot.location_id,
        }
        for k in ("width", "height", "steps", "cfg", "sampler", "batch"):
            if payload.get(k) is not None:
                composed[k] = payload[k]
        if loras:
            # G2-B — pinned selections validated above; the generate.image
            # request builder re-validates and re-pins at commit.
            composed["loras"] = loras
            from app.domain import lora_tags
            composed["runtime_prompt_sha256"] = \
                lora_tags.runtime_prompt_sha256(
                    composed["prompt"], loras)
    else:
        if payload.get("loras"):
            raise CommandError(
                422, "loras apply to the local execution target only — "
                     "they are never carried to simulated generation")
        inner = ("generate.image.img2img" if src
                 else "generate.image.cloud")
        composed = {
            "provider_key": payload.get("provider_key"),
            "model_id": payload.get("model_id"),
            "prompt": comp["prompt"] if comp else prompt,
            "negative_prompt": payload.get("negative_prompt"),
            "execution_target": "cloud",
            "size": payload.get("size"),
            "quality": payload.get("quality"),
            "seed": payload.get("seed"),
            "max_cost_usd": payload.get("max_cost_usd"),
            "scene_id": shot.scene_id,
            "shot_id": shot.id,
            "character_id": char_id or payload.get("character_id"),
            "location_id": shot.location_id,
        }
        if src:
            composed["source_asset_id"] = src
    if comp is not None:
        # Composed-prompt provenance: what context was added, what was
        # omitted by the budget, and the fingerprint the approval pins.
        composed["user_prompt"] = comp["user_prompt"]
        composed["prompt_context"] = {
            "prompt_sha256": comp["prompt_sha256"],
            "context_text": comp["context_text"],
            "sections": comp["sections"],
            "omitted": comp["omitted"],
            "conflicts": comp["conflicts"],
            "warnings": comp["warnings"],
            "budget": comp["budget"],
            "user_over_budget": comp["user_over_budget"],
        }
    if rs_id:
        composed["reference_set_id"] = rs_id
        # Pinned-seed guidance: a set seed becomes the request seed only
        # when the caller didn't choose one (guidance, not an identity
        # guarantee) — matches the inner pipelines' own resolution.
        if composed.get("seed") is None:
            composed["seed"] = rs.seed
        # Forward the caller's stale-approval pins untouched — the
        # inner pipeline re-resolves and compares them.
        for k in ("expected_references", "expected_set"):
            if k in payload:
                composed[k] = payload[k]
    # Shot-state staleness: expected_references fingerprints the SET,
    # but a prompt/source/cast edit between preview and approve would
    # otherwise sail through. The approval pins the shot fingerprint
    # (revision + effective cast + composed bindings); commit recompiles
    # and refuses a mismatch — composition runs again in _job_request,
    # so the check also gates job creation.
    expected_shot = payload.get("expected_shot")
    if expected_shot is not None and \
            expected_shot != _shot_gen_fingerprint(session, shot, composed):
        raise CommandError(
            422, "shot changed since preview — re-preview shot.generate")
    return shot, inner, composed


def _shot_gen_fingerprint(session: Session, shot, composed: dict) -> dict:
    """C4-B — the generation-relevant shot state an approval pins.
    shot.revision catches prompt/source/continuity edits, but cast
    membership lives in shot_characters and doesn't bump the row —
    it is fingerprinted explicitly. The source key covers both image
    (source_asset_id) and video (image_asset_id) compositions."""
    from app.db.models import Asset
    src_id = (composed.get("source_asset_id")
              or composed.get("image_asset_id"))
    src_sha = None
    if src_id:
        _a = session.get(Asset, src_id)
        src_sha = _a.sha256 if _a else None
    return {
        "shot_id": shot.id,
        "revision": shot.revision,
        "prompt": composed.get("prompt"),
        "source_asset_id": src_id,
        # C4-D — a NEW VERSION of the same source asset changes the
        # bytes that would drive generation; pin the content hash too.
        "source_sha256": src_sha,
        "reference_set_id": composed.get("reference_set_id"),
        "continuity": shot.continuity_json or {},
        "cast": sorted(shot_cast_ids(session, shot)),
    }


def _shot_video_params(composed: dict) -> dict:
    """C4-D — the generation-parameter subset a shot.video approval
    pins via expected_params: model, dims, duration, sampling, source.
    Shot STATE is pinned separately by expected_shot."""
    return {k: composed.get(k) for k in (
        "model_key", "negative_prompt", "width", "height", "frames",
        "fps", "steps", "cfg", "seed", "sampler", "device",
        "image_asset_id")}


def _video_default_size(session: Session, spec, image_asset_id,
                        storage=None) -> tuple:
    """C4-D — default output dims for a video request: for i2v, the
    catalog preset whose aspect is nearest the source image's (no
    silent stretch); otherwise the first preset / 832×480."""
    from app.db.models import Asset, AssetVersion
    presets = ((spec.capabilities.get("sizes") or {}).get("presets")
               or []) if spec else []
    if image_asset_id:
        a = session.get(Asset, image_asset_id)
        sw = sh = None
        if a is not None and a.current_version_id:
            v = session.get(AssetVersion, a.current_version_id)
            mj = (v.media_json or {}) if v else {}
            sw, sh = mj.get("width"), mj.get("height")
        if a is not None and not (sw and sh) and storage is not None:
            # Same header-only probe as the asset-list backfill —
            # media_json predates dimension capture on some rows.
            try:
                path = storage.asset_path(session, a)
                if path is not None and path.exists():
                    from PIL import Image
                    with Image.open(path) as im:
                        sw, sh = im.width, im.height
            except Exception:
                sw = sh = None
        if sw and sh:
            import math
            aspect = math.log(sw / sh)
            best = min(
                presets,
                key=lambda p: abs(math.log(
                    p.get("w", 832) / p.get("h", 480)) - aspect),
                default=None)
            if best:
                return best.get("w", 832), best.get("h", 480)
    if presets:
        return presets[0].get("w", 832), presets[0].get("h", 480)
    return 832, 480


def _model_prompt_budget(payload: dict) -> int | None:
    """C5-C — model-specific prompt budget. Cloud image models may
    declare ``prompt_max_chars`` on their catalog entry; local video
    models declare it on the spec's capabilities. Unresolvable → None
    (composer default). Never raises — the inner pipeline remains the
    authority on model eligibility."""
    try:
        if payload.get("model_key"):
            from app.domain import model_catalog
            spec = model_catalog.get(payload.get("model_key") or "")
            v = (spec.capabilities.get("prompt_max_chars")
                 if spec else None)
        else:
            from app.domain import bridge as _bridge
            from app.domain import cloud_cost as _cc
            provider = _bridge.get_provider(payload.get("provider_key"))
            model = (_cc.pick_image_model(provider, payload.get("model_id"))
                     if provider else None)
            v = model.get("prompt_max_chars") if model else None
        return v if isinstance(v, int) and v > 0 else None
    except Exception:
        return None


def _keyframe_fingerprint(kf) -> dict:
    """A3 — the generation-relevant keyframe state an approval pins
    via expected_keyframe: any prompt/settings/continuity edit between
    preview and commit bumps revision and is refused."""
    return {
        "keyframe_id": kf.id,
        "revision": kf.revision,
        "prompt": kf.prompt,
        "settings": kf.settings_json or {},
        "continuity": kf.continuity_json or {},
    }


def _compose_keyframe_generate(session: Session, project: Project,
                               payload: dict) -> tuple:
    """A3 — resolve keyframe.generate into the mock-image request plus
    the composed continuity-aware prompt. Same pinning discipline as
    shot.generate: expected_prompt fingerprints the composed prompt,
    expected_keyframe fingerprints keyframe state. Returns
    (keyframe, request)."""
    from app.domain import keyframes as kd
    from app.domain import prompt_compose
    target = payload.get("execution_target") or "mock"
    if target not in ("mock", "local"):
        raise CommandError(
            422, "keyframe.generate execution_target must be 'mock' or "
                 "'local' — real local inference must be explicitly "
                 "selected")
    kf = _get_keyframe(session, project, payload)
    if kf.status != "active":
        raise CommandError(422, "cannot generate from an archived keyframe")
    shot = session.get(Shot, kf.shot_id)
    if shot is None or shot.project_id != project.id \
            or shot.status != "active":
        raise CommandError(422, "keyframe's shot is archived or missing")
    user_prompt = (payload.get("prompt") or kf.prompt or "").strip()
    if not user_prompt:
        raise CommandError(
            422, "keyframe has no prompt — write one or compose a draft")
    comp = None
    if payload.get("compose_prompt", True):
        comp = prompt_compose.compose_shot_prompt(
            session, project, shot, user_prompt=user_prompt,
            model_max_chars=_model_prompt_budget(payload))
        expected_prompt = payload.get("expected_prompt")
        if expected_prompt is not None and \
                expected_prompt != comp["prompt_sha256"]:
            raise CommandError(
                422, "prompt context changed since preview — "
                     "re-preview keyframe.generate")
    expected_kf = payload.get("expected_keyframe")
    if expected_kf is not None and expected_kf != _keyframe_fingerprint(kf):
        raise CommandError(
            422, "keyframe changed since preview — "
                 "re-preview keyframe.generate")
    settings = kf.settings_json or {}
    seed = payload.get("seed", settings.get("seed", 0))
    if seed is None:
        seed = 0
    req = {
        "command_type": "keyframe.generate",
        "prompt": comp["prompt"] if comp else user_prompt,
        "seed": seed,
        "negative_prompt": payload.get("negative_prompt")
            or kf.negative_prompt or "",
        "keyframe_id": kf.id,
        "shot_id": shot.id,
        "scene_id": shot.scene_id,
        "keyframe_role": kf.role,
        "model_key": payload.get("model_key") or settings.get("model_key"),
        # A3-F3 — the planning state this generation was approved
        # against; keyframe.result refuses if it drifts mid-flight.
        "expected_planning_sha": kd.planning_sha(shot),
        # Provenance: the request records exactly what the approval saw.
        "origin_command_type": "keyframe.generate",
        "keyframe_generate": {
            "keyframe_id": kf.id, "shot_id": shot.id, "role": kf.role,
            "user_prompt": user_prompt,
            "prompt_context": comp,
        },
    }
    if target != "local" and payload.get("loras"):
        raise CommandError(
            422, "loras apply to the local execution target only — "
                 "they are never carried to simulated generation")
    if target == "local":
        # G2-A — explicit local routing onto the real sd.cpp adapters.
        # The request carries everything the adapter validates plus the
        # resolved adapter id compose stamps; commit refuses to dispatch
        # anything else — simulated adapters never substitute.
        if payload.get("mock_hold"):
            raise CommandError(
                422, "mock_hold applies only to the mock target — the "
                     "local adapter has no test barrier")
        local_adapter = payload.get("local_adapter") or "sdcpp-server"
        if local_adapter not in ("sdcpp-server", "sdcpp"):
            raise CommandError(
                422, "local_adapter must be 'sdcpp-server' (persistent "
                     "worker) or 'sdcpp' (subprocess)")
        local_adapter_id = ("gen.image.sdcpp-server"
                            if local_adapter == "sdcpp-server"
                            else "gen.image.sdcpp")
        model_key = req.get("model_key")
        _check_generation(session, project, {
            "prompt": req["prompt"], "model_key": model_key,
            "device": payload.get("device", "auto"),
            "shot_id": shot.id, "scene_id": shot.scene_id,
        }, local_adapter_id)
        from app.domain import compatibility, model_catalog
        spec = model_catalog.get(model_key or "")
        loras = check_loras(session, project, payload.get("loras"),
                             spec, shot=shot)
        if loras and local_adapter != "sdcpp":
            raise CommandError(
                422, "LoRA adapters are supported on the 'sdcpp' "
                     "subprocess adapter only — persistent-server LoRA "
                     "is deferred")
        lora_prompt_guard(req["prompt"], req.get("negative_prompt") or "")
        width = int(payload.get("width") or settings.get("width") or 512)
        height = int(payload.get("height") or settings.get("height") or 512)
        batch = int(payload.get("batch") or settings.get("batch") or 1)
        req.update({
            "execution_target": "local",
            "local_adapter_id": local_adapter_id,
            "width": width,
            "height": height,
            "steps": int(payload.get("steps") or settings.get("steps") or 25),
            "cfg": float(payload.get("cfg") or settings.get("cfg") or 7.0),
            "sampler": payload.get("sampler") or settings.get("sampler"),
            "batch": batch,
            "device": payload.get("device", "auto"),
            "runtime_flavor": payload.get("runtime_flavor"),
            "residency_mode": payload.get("residency_mode"),
            "memory_risk_acknowledged":
                bool(payload.get("memory_risk_acknowledged")),
            "est_vram_bytes": ((compatibility.estimate_vram(
                spec, width, height, batch,
                payload.get("residency_mode")) or 0)
                + LORA_VRAM_OVERHEAD_BYTES * len(loras)) if spec else None,
            "allow_cpu": bool(spec.capabilities.get("cpu_fallback"))
                         if spec else True,
        })
        if loras:
            # G2-B — pinned at compose; the worker re-verifies row+sha
            # before staging so a queued job can never silently shift
            # onto different weights.
            from app.domain import lora_tags
            req["loras"] = loras
            req["runtime_prompt_sha256"] = \
                lora_tags.runtime_prompt_sha256(req["prompt"], loras)
        return kf, req
    hold = parse_mock_hold(payload.get("mock_hold"))
    if hold:
        # Deterministic test barrier for the mock adapter only —
        # keyframe.generate defaults to mock.image.
        req["hold"] = hold
    return kf, req


def _clip_fingerprint(c) -> dict:
    """A4 — generation-relevant motion-clip state the approval pins
    via expected_clip: prompt/motion/camera/timing edits between
    preview and commit are refused."""
    return {
        "clip_id": c.id,
        "revision": c.revision,
        "prompt": c.prompt,
        "motion": c.motion_json or {},
        "camera": c.camera_json or {},
        "duration_frames": c.duration_frames,
        "fps": {"num": c.fps_num, "den": c.fps_den},
        "start_keyframe_id": c.start_keyframe_id,
        "end_keyframe_id": c.end_keyframe_id,
        "seed": c.seed,
        "continuity": c.continuity_json or {},
    }


def _compose_clip_generate(session: Session, project: Project,
                           payload: dict) -> tuple:
    """A4 — resolve clip.generate into the mock-video request plus the
    composed motion-aware prompt. Same pinning discipline as
    keyframe.generate: expected_prompt fingerprints the composed
    prompt, expected_clip fingerprints clip state, and the shot's
    planning sha pins what the result may land against.
    Returns (clip, request)."""
    from app.domain import motion_clips as mc
    from app.domain import prompt_compose
    c = _get_clip(session, project, payload)
    if c.status != "active":
        raise CommandError(422, "cannot generate from an archived motion clip")
    shot = session.get(Shot, c.shot_id)
    if shot is None or shot.project_id != project.id \
            or shot.status != "active":
        raise CommandError(422, "motion clip's shot is archived or missing")
    user_prompt = (payload.get("prompt") or c.prompt or "").strip()
    if not user_prompt:
        raise CommandError(
            422, "motion clip has no prompt — write one or compose a draft")
    # The composed prompt seeds from the clip's motion context
    # (instructions + camera verbs) layered on the user prompt.
    motion = c.motion_json or {}
    camera = c.camera_json or {}
    seed_ctx = " ".join(b for b in (
        motion.get("instructions"),
        f"camera {camera['movement']}" if camera.get("movement") else "",
        (f"follow {camera['follow_mode']}"
         if camera.get("follow_mode") else ""),
        motion.get("temporal_consistency")) if b)
    comp_prompt = f"{user_prompt} {seed_ctx}".strip()
    comp = None
    if payload.get("compose_prompt", True):
        comp = prompt_compose.compose_shot_prompt(
            session, project, shot, user_prompt=comp_prompt,
            model_max_chars=_model_prompt_budget(payload))
        expected_prompt = payload.get("expected_prompt")
        if expected_prompt is not None and \
                expected_prompt != comp["prompt_sha256"]:
            raise CommandError(
                422, "prompt context changed since preview — "
                     "re-preview clip.generate")
    expected_clip = payload.get("expected_clip")
    if expected_clip is not None and expected_clip != _clip_fingerprint(c):
        raise CommandError(
            422, "motion clip changed since preview — "
                 "re-preview clip.generate")
    seed = payload.get("seed", c.seed or 0)
    if seed is None:
        seed = 0
    frames = c.duration_frames or 24
    req = {
        "command_type": "clip.generate",
        "prompt": comp["prompt"] if comp else comp_prompt,
        "seed": seed,
        "negative_prompt": payload.get("negative_prompt")
            or c.negative_prompt or "",
        "clip_id": c.id,
        "shot_id": shot.id,
        "scene_id": shot.scene_id,
        "start_keyframe_id": c.start_keyframe_id,
        "end_keyframe_id": c.end_keyframe_id,
        "duration_frames": frames,
        "fps": {"num": c.fps_num, "den": c.fps_den},
        "width": c.width, "height": c.height,
        "motion": motion, "camera": camera,
        "model_key": payload.get("model_key") or c.model_key,
        # A4 — the planning state this generation was approved
        # against; clip.result refuses if it drifts mid-flight.
        "expected_planning_sha": mc.planning_sha(shot),
        "origin_command_type": "clip.generate",
        "clip_generate": {
            "clip_id": c.id, "shot_id": shot.id,
            "user_prompt": user_prompt,
            "prompt_context": comp,
        },
    }
    hold = parse_mock_hold(payload.get("mock_hold"))
    if hold:
        req["hold"] = hold
    return c, req


def parse_mock_hold(value) -> dict:
    """A3-F2 — validate a deterministic mock barrier spec. The mock
    adapter parks at `at_stage` until `release_file` exists or the
    cancel event fires; `timeout_s` is the failsafe bound."""
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise CommandError(422, "mock_hold must be an object")
    out: dict = {}
    at = value.get("at_stage")
    if at is not None:
        if not isinstance(at, int) or isinstance(at, bool) \
                or at < 1 or at > 8:
            raise CommandError(422, "mock_hold.at_stage must be 1..8")
        out["at_stage"] = at
    rel = value.get("release_file")
    if rel is not None:
        if not isinstance(rel, str) or not rel.strip():
            raise CommandError(422, "mock_hold.release_file must be a path")
        out["release_file"] = rel.strip()
    ts = value.get("timeout_s")
    if ts is not None:
        if not isinstance(ts, (int, float)) or isinstance(ts, bool) \
                or ts <= 0 or ts > 3600:
            raise CommandError(422, "mock_hold.timeout_s must be 0<t<=3600")
        out["timeout_s"] = ts
    return out


def _dialogue_fingerprint(d) -> dict:
    """A5 — generation-relevant segment state the approval pins via
    expected_dialogue: any text/voice/speaker/timing/settings edit
    between preview and commit bumps revision and is refused."""
    from app.domain import dialogue as _dlg
    return {
        "segment_id": d.id,
        "revision": d.revision,
        **_dlg.segment_fingerprint(d),
    }


def _compose_dialogue_generate(session: Session, project: Project,
                               payload: dict) -> dict:
    """A5 — resolve dialogue.generate into the mock-audio request.
    Same pinning discipline as the other generate commands: the
    approval's expected_dialogue fingerprint + expected_sources pins
    are re-checked at request build (execution, not preview).
    Returns the request dict."""
    import hashlib
    from app.domain import dialogue as dlg
    d = _get_segment(session, project, payload)
    if d.status != "active":
        raise CommandError(
            422, "cannot generate from an archived dialogue segment")
    text = (payload.get("text") or d.text or "").strip()
    if not text:
        raise CommandError(
            422, "dialogue segment has no text — write the line first")
    expected = payload.get("expected_dialogue")
    if expected is not None and expected != _dialogue_fingerprint(d):
        raise CommandError(
            422, "dialogue segment changed since preview — "
                 "re-preview dialogue.generate")
    esrc = payload.get("expected_sources")
    if esrc is not None \
            and esrc != dlg.sources_fingerprint(session, d):
        raise CommandError(
            422, "dialogue sources changed since preview — "
                 "re-preview dialogue.generate")
    dur = payload.get("duration_s")
    if dur is None:
        dur = dlg.est_duration_s(text, d.direction)
    else:
        if not isinstance(dur, (int, float)) or isinstance(dur, bool) \
                or dur <= 0 or dur > dlg.MAX_DURATION_S:
            raise CommandError(
                422, f"duration_s must be in (0, {dlg.MAX_DURATION_S}]")
        dur = float(dur)
    seed = payload.get("seed", d.seed if d.seed is not None else 0)
    if seed is None:
        seed = 0
    req = {
        "command_type": "dialogue.generate",
        "segment_id": d.id,
        "text": text,
        "direction": payload.get("direction") or d.direction or "",
        "voice": dlg.resolved_voice(session, d),
        "character_id": d.character_id,
        "language": payload.get("language") or d.language,
        "pronunciation": d.pronunciation_json or {},
        "duration_s": dur,
        "sample_rate": int(payload.get("sample_rate") or 48000),
        "seed": seed,
        "model_key": payload.get("model_key") or d.model_key,
        "origin_command_type": "dialogue.generate",
        "dialogue_generate": {
            "segment_id": d.id,
            "sp_scene_id": d.sp_scene_id,
            "scene_id": d.scene_id,
            "shot_id": d.shot_id,
            "element_id": d.element_id,
            "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "simulated": True,   # deterministic tones — not speech
        },
    }
    hold = parse_mock_hold(payload.get("mock_hold"))
    if hold:
        req["hold"] = hold
    return req


def _compose_shot_video(session: Session, project: Project,
                        payload: dict) -> tuple:
    """C4-D — resolve a shot.video call into the equivalent
    generate.video call + effective payload. Returns (shot,
    "generate.video", composed). Composition is server-side only:
    bindings come from the shot row, never the client.

    Reference sets/cast/location are NOT video-contract inputs — the
    contract takes a prompt + an optional source image, so that is all
    the composed request carries. Descriptive continuity guidance is
    merged INTO the prompt (the only channel the contract supports) —
    never claimed as enforced continuity."""
    try:
        shot = sb.get_shot(session, payload.get("shot_id") or "", project.id)
    except KeyError:
        raise CommandError(404, "shot not found in this project")
    if shot.status != "active":
        raise CommandError(422, "cannot generate video from an archived shot")
    src = (payload.get("image_asset_id")
           or payload.get("source_asset_id") or shot.source_asset_id)
    parts = [str(p).strip() for p in
             (shot.prompt, payload.get("motion_prompt"),
              payload.get("prompt")) if p and str(p).strip()]
    user_prompt = " — ".join(parts)
    if not user_prompt and not src:
        raise CommandError(
            422, "shot has no prompt and no source image — "
                 "write a prompt or bind a source first")
    # C5-C — same deterministic composer as shot.generate: user text
    # verbatim first, then structured context under the model budget.
    # The old ad-hoc 'continuity guidance:' append is superseded by the
    # composer's typed continuity section.
    comp = None
    if payload.get("compose_prompt", True) and user_prompt:
        from app.domain import prompt_compose
        comp = prompt_compose.compose_shot_prompt(
            session, project, shot, user_prompt=user_prompt,
            model_max_chars=_model_prompt_budget(payload))
        expected_prompt = payload.get("expected_prompt")
        if expected_prompt is not None and \
                expected_prompt != comp["prompt_sha256"]:
            raise CommandError(
                422, "prompt context changed since preview — "
                     "re-preview shot.video")
        # No declared hard cap exists for video prompts, but the local
        # text encoder truncates beyond its context window — silently
        # losing user-authored text is not allowed, so oversized user
        # text refuses here rather than degrading at the model. The
        # documented escape hatch is compose_prompt=false + a shorter
        # prompt. (Image models keep their own real 8000-char cap.)
        if comp["user_over_budget"]:
            raise CommandError(
                422, f"prompt is {comp['budget']['user']} characters — "
                     f"over this model's {comp['budget']['limit']}-char "
                     "budget. Shorten the prompt or disable context "
                     "composition (compose_prompt=false).")
    prompt = comp["prompt"] if comp else user_prompt
    if not prompt and not src:
        raise CommandError(
            422, "shot has no prompt and no source image — "
                 "write a prompt or bind a source first")
    composed = {
        "model_key": payload.get("model_key"),
        "prompt": prompt,
        "negative_prompt": payload.get("negative_prompt"),
        "width": payload.get("width"),
        "height": payload.get("height"),
        "frames": payload.get("frames"),
        "fps": payload.get("fps"),
        "steps": payload.get("steps"),
        "cfg": payload.get("cfg"),
        "seed": payload.get("seed"),
        "sampler": payload.get("sampler"),
        "device": payload.get("device", "auto"),
        "image_asset_id": src,
        "shot_id": shot.id,
        "scene_id": shot.scene_id,
        "residency_mode": payload.get("residency_mode"),
        "max_vram_gib": payload.get("max_vram_gib"),
        "memory_risk_acknowledged": payload.get("memory_risk_acknowledged"),
    }
    # generate.video's request builder applies int()/default fallbacks
    # to ABSENT keys — a present-but-None value would crash them, so
    # unset fields are simply omitted.
    composed = {k: v for k, v in composed.items() if v is not None}
    if comp is not None:
        composed["user_prompt"] = comp["user_prompt"]
        composed["prompt_context"] = {
            "prompt_sha256": comp["prompt_sha256"],
            "context_text": comp["context_text"],
            "sections": comp["sections"],
            "omitted": comp["omitted"],
            "conflicts": comp["conflicts"],
            "warnings": comp["warnings"],
            "budget": comp["budget"],
            "user_over_budget": comp["user_over_budget"],
        }
    # Same approval-pin contract as shot.generate — a shot edit between
    # preview and commit refuses rather than silently regenerating.
    expected_shot = payload.get("expected_shot")
    if expected_shot is not None and \
            expected_shot != _shot_gen_fingerprint(session, shot, composed):
        raise CommandError(
            422, "shot changed since preview — re-preview shot.video")
    # Parameters are pinned too — approving a 33-frame preview and
    # committing 129 frames is a stale approval, not a new choice.
    expected_params = payload.get("expected_params")
    if expected_params is not None and \
            expected_params != _shot_video_params(composed):
        raise CommandError(
            422, "generation parameters changed since preview — "
                 "re-preview shot.video")
    return shot, "generate.video", composed


def _validate_reference_weight(weight, *, allow_none: bool = False) -> None:
    """C3-D1 — optional per-link guidance strength must be a real
    number inside the declared range; bools and non-numerics refuse."""
    if weight is None:
        if allow_none:
            return
        return  # absent weight is fine on link (defaults to NULL)
    if isinstance(weight, bool) or not isinstance(weight, (int, float)):
        raise CommandError(422, "weight must be a number")
    if not (sb.REFERENCE_WEIGHT_MIN <= weight <= sb.REFERENCE_WEIGHT_MAX):
        raise CommandError(
            422, f"weight must be {sb.REFERENCE_WEIGHT_MIN}–"
                 f"{sb.REFERENCE_WEIGHT_MAX} (got {weight})")


def _resolve_project_image(session: Session, storage, project: Project,
                           aid: str, label: str):
    """Project-owned image asset → (row, resolved CAS path) after the
    byte-level safety decode. Shared by every image-input commit path."""
    from app.db.models import Asset
    from app.domain import image_safety
    a = session.get(Asset, aid or "")
    if a is None or a.project_id != project.id:
        raise CommandError(404, f"{label} asset not found in project")
    if a.kind != "image":
        raise CommandError(422, f"{label} asset must be an image")
    if storage is None:
        raise CommandError(500, "storage unavailable")
    p = storage.asset_path(session, a)
    if p is None or not p.exists():
        raise CommandError(422, f"{label} asset bytes missing")
    try:
        image_safety.inspect_image(p.read_bytes())
    except Exception as exc:
        raise CommandError(
            422, f"{label} image failed safety inspection: {exc}")
    return a, p


def _validate(session: Session, project: Project, command_type: str, payload: dict) -> list[str]:
    warnings: list[str] = []
    if command_type == "generate.image.mock":
        if not (payload.get("prompt") or "").strip():
            raise CommandError(422, "prompt is required for image generation")
        warnings.append("Uses the mock adapter — output is a placeholder, not AI inference")
    if command_type == "generate.image":
        _check_generation(session, project, payload, "gen.image.sdcpp")
        if payload.get("loras"):
            # G2-B — same checks as commit, surfaced at preview.
            from app.domain import model_catalog as _mc
            from app.db.models import Shot as _Shot
            _shot = session.get(_Shot, payload["shot_id"]) \
                if payload.get("shot_id") else None
            if _shot is not None and _shot.project_id != project.id:
                _shot = None
            check_loras(session, project, payload["loras"],
                         _mc.get(payload.get("model_key") or ""),
                         shot=_shot)
            lora_prompt_guard(
                payload.get("prompt") or "",
                payload.get("negative_prompt") or "")
    if command_type == "generate.image.persistent":
        _check_generation(session, project, payload, "gen.image.sdcpp-server")
        if payload.get("loras"):
            raise CommandError(
                422, "LoRA adapters are supported on the 'sdcpp' "
                     "subprocess adapter only — persistent-server LoRA "
                     "is deferred")
        warnings.append(
            "Experimental persistent worker — keeps the model resident between jobs; "
            "not yet validated for production use")
    if command_type == "generate.video":
        _check_video_generation(session, project, payload)
    if command_type == "generate.text.cloud":
        # C2.0a — simulated remote lifecycle. Eligibility is catalog-
        # driven: the provider must document a T1 official-API text path;
        # execution_target must be explicitly "cloud" (local stays the
        # default). No credentials are read and nothing billable runs —
        # the adapter is a mock. Estimates are labeled estimates.
        from app.domain import bridge as _bridge
        from app.domain import cloud_cost as _cc
        provider = _bridge.get_provider(payload.get("provider_key"))
        if provider is None:
            raise CommandError(404, "provider not found in catalog")
        if payload.get("execution_target") != "cloud":
            raise CommandError(422, "cloud generation requires explicit "
                                    "execution_target 'cloud' — local is "
                                    "the default and must be opted out of")
        prompt = (payload.get("prompt") or "").strip()
        if not prompt:
            raise CommandError(422, "prompt is required")
        if len(prompt) > 8000:
            raise CommandError(422, "prompt exceeds 8000 characters")
        strat = _cc.t1_text_strategy(provider)
        if strat is None:
            raise CommandError(422, "no documented T1 text API path — "
                                    "provider not eligible for cloud text")
        if _bridge.record_stale(strat):
            warnings.append("Documented strategy evidence needs re-check — "
                            "this simulation proceeds on stale evidence only")
        model = _cc.pick_text_model(provider, payload.get("model_id"))
        if payload.get("model_id") and model is None:
            raise CommandError(422, f"unknown text model '{payload['model_id']}'")
        if model is None:
            raise CommandError(422, "no text-capable model for this provider")
        est = _cc.estimate_text_cost(model, prompt)
        cost_txt = (f"~${est['est_cost_usd']:.4f}" if est["est_cost_usd"]
                    is not None else "unknown (no catalog rates)")
        warnings.append(f"Cloud execution sends: {_cc.data_out_summary(provider, prompt)}")
        warnings.append(
            f"Cost is an ESTIMATE only ({cost_txt}) — no durable spend "
            "ledger or budget enforcement exists yet, and no billable "
            "execution happens in this slice")
        from app.domain.workers.rest_providers import REST_PROVIDER_KEYS
        if provider.get("key") in REST_PROVIDER_KEYS:
            warnings.append(
                "Runs through the REST contract adapter over a SIMULATED "
                "transport — documented request/response shapes with no "
                "network egress; output can never be verified_remote")
        else:
            warnings.append("Runs on the MOCK remote provider — simulated "
                            "lifecycle only; output can never be verified_remote")
    if command_type == "generate.image.cloud":
        # C3-A — simulated cloud image lifecycle. Eligibility is
        # catalog-driven (T1 official-API image strategy + image model);
        # execution_target must be explicitly "cloud". No credentials
        # are read and nothing billable runs — the transport is a
        # MockTransport fixture; output can never be verified_remote.
        from app.domain import bridge as _bridge
        from app.domain import cloud_cost as _cc
        from app.domain.workers.rest_image_providers import (
            IMAGE_REST_KEYS)
        provider = _bridge.get_provider(payload.get("provider_key"))
        if provider is None:
            raise CommandError(404, "provider not found in catalog")
        if payload.get("execution_target") != "cloud":
            raise CommandError(422, "cloud generation requires explicit "
                                    "execution_target 'cloud' — local is "
                                    "the default and must be opted out of")
        prompt = (payload.get("prompt") or "").strip()
        if not prompt:
            raise CommandError(422, "prompt is required")
        if len(prompt) > 8000:
            raise CommandError(422, "prompt exceeds 8000 characters")
        strat = _cc.t1_image_strategy(provider)
        if strat is None:
            raise CommandError(422, "no documented T1 image API path — "
                                    "provider not eligible for cloud image")
        if _bridge.record_stale(strat):
            warnings.append("Documented strategy evidence needs re-check — "
                            "this simulation proceeds on stale evidence only")
        model = _cc.pick_image_model(provider, payload.get("model_id"))
        if payload.get("model_id") and model is None:
            raise CommandError(
                422, f"unknown image model '{payload['model_id']}'")
        if model is None:
            raise CommandError(422, "no image-capable model for this provider")
        if payload.get("provider_key") not in IMAGE_REST_KEYS:
            raise CommandError(
                422, f"no image contract implemented for provider "
                     f"'{payload.get('provider_key')}' — C3-A covers: "
                     + ", ".join(IMAGE_REST_KEYS))
        est = _cc.estimate_image_cost(
            model, count=1, size=payload.get("size"),
            quality=payload.get("quality"), prompt=prompt)
        if est["est_cost_usd"] is None:
            raise CommandError(
                422, {"error": "pricing_unavailable",
                      "detail": "catalog pricing for this model is missing, "
                                "stale, or not estimable — refusing rather "
                                "than guessing a billable amount"})
        warnings.append(
            f"Cloud execution sends: {_cc.data_out_summary(provider, prompt)}")
        warnings.append(
            f"Cost is an ESTIMATE only (~${est['est_cost_usd']:.4f}, "
            f"{est['unit']}) — simulated accounting on this run; "
            "no billable execution happens in C3-A")
        if int(payload.get("count") or 1) != 1:
            raise CommandError(422, "C3-A supports exactly one image per job")
        for ref in ("scene_id", "shot_id", "character_id", "world_id",
                    "location_id", "reference_asset_id"):
            if payload.get(ref) is not None:
                warnings.append(
                    f"Filmmaking metadata attached: {ref}")
        warnings.append(
            "Runs on a SIMULATED transport — documented request/response "
            "shapes with no network egress; output is a deterministic "
            "test PNG and can never be verified_remote")
    if command_type == "generate.image.img2img":
        # C3-D2 — simulated image-to-image. Capability negotiation is
        # fail-closed at two layers: the catalog model must declare
        # editing.img2img AND the provider must have an implemented
        # edits contract (spec.edit_path). Catalog metadata alone can
        # never enable the mode.
        from app.domain import bridge as _bridge
        from app.domain import cloud_cost as _cc
        from app.domain.providers import catalog as _pc
        from app.domain.workers.rest_image_providers import IMAGE_SPECS
        provider = _bridge.get_provider(payload.get("provider_key"))
        if provider is None:
            raise CommandError(404, "provider not found in catalog")
        if payload.get("execution_target") != "cloud":
            raise CommandError(422, "cloud generation requires explicit "
                                    "execution_target 'cloud' — local is "
                                    "the default and must be opted out of")
        prompt = (payload.get("prompt") or "").strip()
        if not prompt:
            raise CommandError(422, "prompt is required")
        if len(prompt) > 8000:
            raise CommandError(422, "prompt exceeds 8000 characters")
        strat = _cc.t1_image_strategy(provider)
        if strat is None:
            raise CommandError(422, "no documented T1 image API path — "
                                    "provider not eligible for cloud image")
        if _bridge.record_stale(strat):
            warnings.append("Documented strategy evidence needs re-check — "
                            "this simulation proceeds on stale evidence only")
        model = _cc.pick_image_model(provider, payload.get("model_id"))
        if payload.get("model_id") and model is None:
            raise CommandError(
                422, f"unknown image model '{payload['model_id']}'")
        if model is None:
            raise CommandError(422, "no image-capable model for this provider")
        caps = _pc.model_editing_caps(provider["key"], model["id"])
        if not caps.get("img2img"):
            raise CommandError(
                422, f"model '{model['id']}' does not declare img2img "
                     "editing support — unsupported modes fail closed")
        spec = IMAGE_SPECS.get(provider["key"])
        if spec is None or spec.edit_path is None:
            raise CommandError(
                422, f"no img2img edits contract implemented for provider "
                     f"'{provider['key']}' — a catalog declaration alone "
                     "does not enable an unimplemented provider operation")
        if int(payload.get("count") or 1) != 1:
            raise CommandError(422, "C3-D2 supports exactly one image per job")
        src = session.get(Asset, payload.get("source_asset_id") or "")
        if src is None or src.project_id != project.id:
            raise CommandError(404, "source image asset not found in project")
        if src.kind != "image":
            raise CommandError(422, "source asset must be an image")
        if payload.get("reference_set_id"):
            if payload.get("reference_asset_ids"):
                raise CommandError(
                    422, "reference_set_id and reference_asset_ids "
                         "are mutually exclusive")
            try:
                _, entries, refset_weights = _refset_refs(
                    session, project, payload)
            except KeyError:
                raise CommandError(404, "reference set not found in this project") from None
            refs = [e["asset_id"] for e in entries]
            weights = refset_weights
        else:
            refs = list(payload.get("reference_asset_ids") or [])
            weights = payload.get("reference_weights")
        if len(refs) > int(caps.get("max_reference_images") or 0):
            raise CommandError(
                422, f"model accepts at most "
                     f"{caps.get('max_reference_images') or 0} "
                     "reference image(s)")
        seen = {src.id}
        for rid in refs:
            if rid in seen:
                raise CommandError(422, "duplicate asset in source/references")
            seen.add(rid)
            r = session.get(Asset, rid)
            if r is None or r.project_id != project.id:
                raise CommandError(404, "reference image asset not found "
                                        "in project")
            if r.kind != "image":
                raise CommandError(422, "reference asset must be an image")
        if weights:
            if not caps.get("reference_weights"):
                raise CommandError(
                    422, "this model does not implement reference weights")
            if len(weights) != len(refs):
                raise CommandError(
                    422, "reference_weights must match reference_asset_ids")
            for w in weights:
                _validate_reference_weight(w)
        est = _cc.estimate_image_cost(
            model, count=1, size=payload.get("size"),
            quality=payload.get("quality"), prompt=prompt)
        if est["est_cost_usd"] is None:
            raise CommandError(
                422, {"error": "pricing_unavailable",
                      "detail": "catalog pricing for this model is missing, "
                                "stale, or not estimable — refusing rather "
                                "than guessing a billable amount"})
        warnings.append(
            f"Cloud execution sends: {_cc.data_out_summary(provider, prompt)} "
            "+ source image bytes"
            + (" + reference image bytes" if refs else ""))
        warnings.append(
            f"Cost is an ESTIMATE only (~${est['est_cost_usd']:.4f}, "
            f"{est['unit']}) — simulated accounting on this run; "
            "no billable execution happens in C3-D2")
        warnings.append(
            "Runs on a SIMULATED edits transport — output is a new asset; "
            "the source image is never modified")
    if command_type == "generate.image.edit":
        # C3-D3 — simulated inpaint/outpaint. Same two-layer fail-closed
        # negotiation as img2img: catalog capability AND implemented
        # contract (spec.inpaint_path / spec.outpaint_path).
        from app.domain import bridge as _bridge
        from app.domain import cloud_cost as _cc
        from app.domain import image_edit
        from app.domain.providers import catalog as _pc
        from app.domain.workers.rest_image_providers import IMAGE_SPECS
        operation = payload.get("operation")
        if operation not in ("inpaint", "outpaint"):
            raise CommandError(
                422, "operation must be 'inpaint' or 'outpaint'")
        cap_key = "mask_inpaint" if operation == "inpaint" else "outpaint"
        provider = _bridge.get_provider(payload.get("provider_key"))
        if provider is None:
            raise CommandError(404, "provider not found in catalog")
        if payload.get("execution_target") != "cloud":
            raise CommandError(422, "cloud generation requires explicit "
                                    "execution_target 'cloud' — local is "
                                    "the default and must be opted out of")
        prompt = (payload.get("prompt") or "").strip()
        if not prompt:
            raise CommandError(422, "prompt is required")
        if len(prompt) > 8000:
            raise CommandError(422, "prompt exceeds 8000 characters")
        strat = _cc.t1_image_strategy(provider)
        if strat is None:
            raise CommandError(422, "no documented T1 image API path — "
                                    "provider not eligible for cloud image")
        model = _cc.pick_image_model(provider, payload.get("model_id"))
        if payload.get("model_id") and model is None:
            raise CommandError(
                422, f"unknown image model '{payload['model_id']}'")
        if model is None:
            raise CommandError(422, "no image-capable model for this provider")
        caps = _pc.model_editing_caps(provider["key"], model["id"])
        if not caps.get(cap_key):
            raise CommandError(
                422, f"model '{model['id']}' does not declare {operation} "
                     "editing support — unsupported modes fail closed")
        spec = IMAGE_SPECS.get(provider["key"])
        spec_path = (spec.inpaint_path if operation == "inpaint"
                     else spec.outpaint_path) if spec else None
        if spec_path is None:
            raise CommandError(
                422, f"no {operation} contract implemented for provider "
                     f"'{provider['key']}' — a catalog declaration alone "
                     "does not enable an unimplemented provider operation")
        if int(payload.get("count") or 1) != 1:
            raise CommandError(422, "C3-D3 supports exactly one image per job")
        src = session.get(Asset, payload.get("source_asset_id") or "")
        if src is None or src.project_id != project.id:
            raise CommandError(404, "source image asset not found in project")
        if src.kind != "image":
            raise CommandError(422, "source asset must be an image")
        if operation == "inpaint":
            mask = session.get(Asset, payload.get("mask_asset_id") or "")
            if mask is None or mask.project_id != project.id:
                raise CommandError(
                    404, "mask asset not found in project")
            if mask.kind != "image":
                raise CommandError(422, "mask asset must be an image")
            if mask.id == src.id:
                raise CommandError(
                    422, "mask must be a distinct asset from the source")
        else:
            try:
                out_w = int(payload.get("out_width"))
                out_h = int(payload.get("out_height"))
            except (TypeError, ValueError):
                raise CommandError(
                    422, "outpaint requires explicit integer "
                         "out_width/out_height")
            if not (1 <= out_w <= image_edit.MAX_OUT_DIM
                    and 1 <= out_h <= image_edit.MAX_OUT_DIM):
                raise CommandError(
                    422, f"outpaint dimensions must be 1–"
                         f"{image_edit.MAX_OUT_DIM} px")
            if payload.get("placement") not in image_edit.PLACEMENTS:
                raise CommandError(
                    422, "placement must be one of: "
                         + ", ".join(image_edit.PLACEMENTS))
        refs = list(payload.get("reference_asset_ids") or [])
        if len(refs) > int(caps.get("max_reference_images") or 0):
            raise CommandError(
                422, f"model accepts at most "
                     f"{caps.get('max_reference_images') or 0} "
                     "reference image(s)")
        seen = {src.id}
        for rid in refs:
            if rid in seen:
                raise CommandError(422, "duplicate asset in source/references")
            seen.add(rid)
            r = session.get(Asset, rid)
            if r is None or r.project_id != project.id:
                raise CommandError(404, "reference image asset not found "
                                        "in project")
            if r.kind != "image":
                raise CommandError(422, "reference asset must be an image")
        est = _cc.estimate_image_cost(
            model, count=1, size=payload.get("size"),
            quality=payload.get("quality"), prompt=prompt)
        if est["est_cost_usd"] is None:
            raise CommandError(
                422, {"error": "pricing_unavailable",
                      "detail": "catalog pricing for this model is missing, "
                                "stale, or not estimable — refusing rather "
                                "than guessing a billable amount"})
        warnings.append(
            f"Cloud execution sends: {_cc.data_out_summary(provider, prompt)} "
            "+ source image bytes"
            + (" + mask bytes" if operation == "inpaint" else ""))
        warnings.append(
            f"Cost is an ESTIMATE only (~${est['est_cost_usd']:.4f}, "
            f"{est['unit']}) — simulated accounting on this run; "
            "no billable execution happens in C3-D3")
        warnings.append(
            "Runs on a SIMULATED edit transport — output is a new asset; "
            "source and mask assets are never modified")
    if command_type in ("spend.budget_set", "spend.budget_remove"):
        if payload.get("target", "project") not in ("project", "global"):
            raise CommandError(422, "target must be 'project' or 'global'")
        if payload.get("scope") not in ("session", "day", "month", "lifetime"):
            raise CommandError(422, "scope must be session, day, month, or lifetime")
        if command_type == "spend.budget_set":
            if payload.get("limit_usd") is None:
                raise CommandError(422, "limit_usd is required")
            warnings.append(
                "Budget edits are forward-only — existing open "
                "reservations are never reduced or released")
        else:
            warnings.append(
                "Removing a budget leaves that scope unconstrained")
        if payload.get("target") == "global":
            warnings.append("Global budgets apply to ALL projects")
    if command_type == "cloud.live.enable":
        for f in ("provider_key", "model_id", "credential_ref"):
            if not str(payload.get(f) or "").strip():
                raise CommandError(422, f"{f} is required")
        warnings.append(
            "Stage A — this grants only the opt-in flag. No live "
            "transport exists in this build; dispatch is unreachable.")
    if command_type == "cloud.live.disable":
        if not payload.get("provider_key"):
            raise CommandError(422, "provider_key is required")
        warnings.append(
            "Open financial reservations are never released by "
            "disabling — they settle or reconcile normally")
    if command_type == "cloud.live.disable_all":
        warnings.append(
            "Kills ALL live dispatch and revokes every provider grant. "
            "Already-submitted provider work cannot be un-submitted — "
            "open reservations stay until settled or reconciled")
    if command_type == "cloud.live.resume":
        warnings.append(
            "Lifting the kill switch does not re-enable providers — "
            "each must be granted again explicitly")
    if command_type == "cloud.live.validate_arm":
        for f in ("credential_ref", "prompt", "max_output_tokens",
                  "max_cost_usd"):
            if payload.get(f) is None or str(payload.get(f)) == "":
                raise CommandError(422, f"{f} is required")
        warnings.append(
            "B2a — arms a single-use permit for one DeepSeek request. "
            "It is consumed the moment dispatch is attempted; nothing "
            "is sent until cloud.live.validate_run.")
    if command_type == "cloud.live.validate_run":
        warnings.append(
            "Consumes the armed permit — exactly one dispatch attempt. "
            "Ambiguous outcomes hold the reservation for explicit "
            "reconcile; nothing is retried automatically.")
    if command_type == "cloud.live.validate_disarm":
        for f in ("permit_id", "permit_fingerprint"):
            if payload.get(f) is None or str(payload.get(f)) == "":
                raise CommandError(422, f"{f} is required")
        warnings.append(
            "Voids the armed permit permanently — it can never be "
            "consumed afterward. Grants no authority; use it to clear "
            "a stale, expired, or unwanted arm so a new arm can "
            "proceed.")
    if command_type == "spend.reconcile":
        if not payload.get("job_id"):
            raise CommandError(422, "job_id is required")
        if payload.get("outcome") not in ("confirmed_charge",
                                          "confirmed_no_charge",
                                          "still_unknown"):
            raise CommandError(422, "outcome must be confirmed_charge, "
                                    "confirmed_no_charge, or still_unknown")
        warnings.append(
            "Reconciliation is your attestation about remote billing — "
            "ambiguous exposure stays reserved until confirmed")
    if command_type in {"project.archive", "project.restore", "project.duplicate"}:
        warnings.append("Applies to the whole project")
    if command_type == "project.delete":
        if (payload.get("confirm_name") or "") != project.name:
            raise CommandError(422, "type the project name to confirm deletion")
        open_holds = session.execute(
            select(func.count()).select_from(SpendReservation).where(
                SpendReservation.project_id == project.id,
                SpendReservation.status == "open")).scalar_one()
        if open_holds:
            warnings.append(
                f"{open_holds} unresolved spend reservation(s) — "
                "deletion will be refused until they are reconciled")
        warnings.append("Permanent — assets and history are removed; only backups survive")
    if command_type == "project.update_settings":
        for k in payload:
            if k not in PROJECT_SETTING_FIELDS and k != "settings":
                raise CommandError(422, f"unknown settings field '{k}'")
        if "storage_location_id" in payload and payload["storage_location_id"]:
            if session.get(StorageLocation, payload["storage_location_id"]) is None:
                raise CommandError(404, "storage location not found")
        if "backup_dir" in payload and payload["backup_dir"]:
            from pathlib import Path as _P
            if not _P(payload["backup_dir"]).is_absolute():
                raise CommandError(422, "backup_dir must be an absolute path")
            from app.domain import backup_dest as _bd
            res = _bd.validate_destination(payload["backup_dir"])
            for e in res["errors"]:
                warnings.append(f"backup_dir: {e}")
    if command_type == "asset.import":
        if not (payload.get("source_path") or "").strip():
            raise CommandError(422, "source_path is required")
    if command_type.startswith("bridge."):
        from app.domain import bridge as _bridge
        warnings += _bridge.validate_dispatch(
            session, project, command_type, payload)[0]
    if command_type == "asset.share":
        asset = session.get(Asset, payload.get("asset_id") or "")
        if asset is None or asset.project_id != project.id:
            raise CommandError(404, "asset not found in this project")
        if asset.status != "ready":
            raise CommandError(409, "only verified assets can be shared")
    if command_type == "asset.link":
        asset = session.get(Asset, payload.get("asset_id") or "")
        if asset is None or asset.scope != "shared":
            raise CommandError(404, "shared asset not found")
        if asset.project_id == project.id:
            raise CommandError(409, "asset already belongs to this project")
        if payload.get("mode", "link") not in ("link", "copy"):
            raise CommandError(422, "mode must be 'link' or 'copy'")
    if command_type == "backup.restore":
        from app.db.models import BackupRun
        run = session.get(BackupRun, payload.get("backup_run_id") or "")
        if run is None or run.status != "succeeded" or run.project_id != project.id:
            raise CommandError(404, "successful backup run not found for this project")
    if command_type == "backup.import":
        if not (payload.get("package_path") or "").strip():
            raise CommandError(422, "package_path is required")
    if command_type == "asset.relink":
        relink_asset = session.get(Asset, payload.get("asset_id") or "")
        if relink_asset is None or relink_asset.project_id != project.id:
            raise CommandError(404, "asset not found in this project")
        if not (payload.get("source_path") or "").strip():
            raise CommandError(422, "source_path is required")
    if command_type == "asset.waveform":
        wave_asset = session.get(Asset, payload.get("asset_id") or "")
        if wave_asset is None or wave_asset.project_id != project.id:
            raise CommandError(404, "asset not found in this project")
        if wave_asset.kind != "audio":
            raise CommandError(
                422, f"waveform needs an audio asset — "
                     f"'{wave_asset.name}' is kind '{wave_asset.kind}'")
        wave_ver = session.get(
            AssetVersion, wave_asset.current_version_id)
        wave_probe = ((wave_ver.media_json or {}).get("probe") or {}) \
            if wave_ver is not None else {}
        if not wave_probe.get("ok"):
            raise CommandError(
                422, "audio asset has no usable probe — a waveform "
                     "cannot be built for unmeasured or undecodable "
                     "audio")
    if command_type == "asset.proxy.generate":
        # P-3 — admission runs the same refusal matrix the job will
        # apply; refuse at approval time, never silently at execution.
        from app.domain import proxy as pxd
        px_asset = session.get(Asset, payload.get("asset_id") or "")
        if px_asset is None or px_asset.project_id != project.id:
            raise CommandError(404, "asset not found in this project")
        if px_asset.kind != "video":
            raise CommandError(
                422, f"proxies need a video asset — "
                     f"'{px_asset.name}' is kind '{px_asset.kind}'")
        prof = payload.get("profile") or pxd.DEFAULT_PROFILE
        if prof not in pxd.PROFILES:
            raise CommandError(
                422, f"profile must be one of "
                     f"{', '.join(sorted(pxd.PROFILES))}")
        px_ver = session.get(
            AssetVersion, px_asset.current_version_id)
        px_probe = ((px_ver.media_json or {}).get("probe") or {}) \
            if px_ver is not None else {}
        reasons = pxd.admission(px_probe)
        if reasons:
            raise CommandError(422, "; ".join(reasons))
        in_flight = session.execute(
            select(func.count()).select_from(GenerationJob).where(
                GenerationJob.project_id == project.id,
                GenerationJob.adapter_id == "ops.asset.proxy",
                GenerationJob.status.in_(("queued", "running")))
        ).scalar() or 0
        if in_flight >= pxd.MAX_QUEUED_JOBS:
            raise CommandError(
                409, f"{in_flight} proxy jobs already queued/running "
                     f"— the per-project bound is {pxd.MAX_QUEUED_JOBS}")
        if not payload.get("regenerate"):
            from app.domain.media import binaries, supervise
            from app.domain import timeline_export as _tx
            ff = binaries.ffmpeg()
            if ff is not None and px_probe.get("ok"):
                try:
                    contract = pxd.contract_for(
                        px_ver.sha256, px_probe, prof,
                        encoder=_tx.h264_encoder(ff["path"], supervise.run),
                        toolchain=binaries.toolchain_info())
                    fp = pxd.fingerprint(contract)
                    existing_px = pxd.lookup(
                        session, project.id, fp, px_ver.sha256)
                    if existing_px is not None \
                            and existing_px.status == "ready":
                        warnings.append(
                            "a ready proxy already matches this "
                            "source+contract — commit reuses it")
                except (ValueError, KeyError):
                    pass  # toolchain resolution issues surface at commit
    if command_type == "asset.proxy.delete":
        _proxy_delete_rows(session, project, payload)
    # ---- M2: scenes / shots / cast / entity assets ----
    if command_type == "scene.create":
        if not (payload.get("title") or "").strip():
            raise CommandError(422, "scene title is required")
        _check_storyboard_links(session, project, payload)
    if command_type in ("scene.update", "scene.archive", "scene.unarchive",
                        "scene.revert", "scene.duplicate", "scene.move"):
        _get_scene(session, project, payload)
        if command_type == "scene.update":
            _check_storyboard_links(session, project, payload)
    if command_type.startswith("scene.cast."):
        _get_scene(session, project, payload)
        _get_character(session, project, payload)
        try:
            sb.parse_scene_cast_fields(payload.get("role"), payload.get("notes"))
        except sb.CastStateError as e:
            raise CommandError(422, str(e)) from None
        if command_type != "scene.cast.assign":
            _require_scene_cast(session, project, payload)
    if command_type == "shot.create":
        _get_scene(session, project, payload)
        _check_storyboard_links(session, project, payload)
        _check_shot_fields(payload)
        _check_shot_planning(session, project, payload)
        _check_shot_bindings(session, project, None, payload,
                             cast_known=False)
    if command_type in ("shot.update", "shot.archive", "shot.unarchive",
                        "shot.revert", "shot.duplicate", "shot.move"):
        shot = _get_shot(session, project, payload)
        if command_type == "shot.update":
            _check_storyboard_links(session, project, payload)
            _check_shot_fields(payload)
            _check_shot_planning(session, project, payload)
            _check_shot_bindings(session, project, shot, payload,
                                 cast_known=True)
    if command_type == "shot.generate":
        # C4-B — compose bindings → effective payload, then run the
        # REAL inner-pipeline validation (caps, refs, cost, seed).
        _shot, _inner, _composed = _compose_shot_generate(
            session, project, payload)
        warnings += _validate(session, project, _inner, _composed)
    if command_type == "shot.video":
        # C4-D — same discipline for video: compose → the REAL
        # generate.video validation (modality, install state, i2v
        # support, frames/fps/device bounds).
        _vshot, _vinner, _vcomposed = _compose_shot_video(
            session, project, payload)
        warnings += _validate(session, project, _vinner, _vcomposed)
    if command_type.startswith("keyframe."):
        _validate_keyframe(session, project, command_type, payload)
        if command_type == "keyframe.generate" \
                and payload.get("execution_target") == "local":
            warnings.append(
                "Runs REAL local inference via sd.cpp — output is "
                "genuine model output, not a simulated placeholder")
    if command_type.startswith("clip."):
        _validate_clip(session, project, command_type, payload)
    if command_type.startswith("dialogue."):
        _validate_dialogue(session, project, command_type, payload)
    if command_type.startswith("assembly."):
        _validate_assembly(session, project, command_type, payload)
    if command_type == "sim.gpu.work":
        # A7 — deterministic simulated GPU work. Validates the request
        # shape; admission itself is the scheduler's claim-time call.
        est = payload.get("est_vram_bytes")
        if est is not None and (not isinstance(est, int)
                                or isinstance(est, bool) or est <= 0):
            raise CommandError(
                422, "est_vram_bytes must be a positive integer")
        dev = payload.get("device")
        if dev is not None and not (
                dev in ("auto", "cpu")
                or (isinstance(dev, int) and not isinstance(dev, bool))):
            raise CommandError(
                422, "device must be 'auto', 'cpu', or a GPU index")
        req = payload.get("requires") or []
        if isinstance(req, str):
            req = [req]
        bad = [r for r in req if r not in ("cuda", "vulkan", "directml")]
        if bad:
            raise CommandError(
                422, f"unknown backend requirement(s): {', '.join(bad)}")
        warnings.append(
            "Simulated GPU work — a scheduler test double, not inference")
    if command_type == "cloud.plan":
        # A7 — provider-neutral planning preview. Read-only resolver;
        # commit records the approval (and its fingerprint) only.
        if not payload.get("provider_key"):
            raise CommandError(422, "provider_key is required")
        if not (payload.get("task") or "").strip():
            raise CommandError(422, "task is required")
        from app.domain.providers import catalog as _pc
        if _pc.get_provider(payload["provider_key"]) is None:
            raise CommandError(404, "provider not found in catalog")
    if command_type == "shot.move" and payload.get("to_scene_id"):
        _get_scene(session, project, {"scene_id": payload["to_scene_id"]})
    if command_type.startswith("shot.cast."):
        _get_shot(session, project, payload)
        _get_character(session, project, payload)
        _check_cast_state(session, project, payload, partial=command_type != "shot.cast.assign")
        if command_type != "shot.cast.assign":
            _require_shot_cast(session, project, payload)
    if command_type == "character.duplicate":
        _get_character(session, project, payload)
    # ---- A1: screenplay + shot-list ----
    if command_type == "screenplay.create":
        if not (payload.get("title") or "").strip():
            raise CommandError(422, "screenplay title is required")
    if command_type in ("screenplay.update", "screenplay.archive",
                        "screenplay.unarchive", "screenplay.revert",
                        "screenplay.move"):
        _get_screenplay(session, project, payload)
        if command_type == "screenplay.update" \
                and "title" in payload \
                and not (payload.get("title") or "").strip():
            raise CommandError(422, "screenplay title cannot be empty")
    if command_type == "screenplay_scene.create":
        _get_screenplay(session, project, payload)
    if command_type in ("screenplay_scene.update", "screenplay_scene.delete",
                        "screenplay_scene.move"):
        sps_row = _get_sp_scene(session, project, payload)
        if command_type == "screenplay_scene.update":
            for k in ("location_id", "scene_id"):
                if k in payload and payload[k] is not None:
                    model = sb.ENTITY_MODELS["location"] \
                        if k == "location_id" else Scene
                    row = session.get(model, payload[k])
                    if row is None or row.project_id != project.id:
                        label = "location" if k == "location_id" else "scene"
                        raise CommandError(
                            404, f"{label} not found in this project")
            if "elements" in payload:
                if not isinstance(payload["elements"], list):
                    raise CommandError(422, "elements must be a list")
                for el in payload["elements"]:
                    if el.get("kind", "action") not in spd.ELEMENT_KINDS:
                        raise CommandError(
                            422, f"unknown element kind '{el.get('kind')}'")
                    if el.get("character_id") is not None:
                        try:
                            sb.get_character(session, el["character_id"],
                                             project.id)
                        except KeyError:
                            raise CommandError(
                                404, "character not found in this project") from None
                # A5-F2 — elements omitted from the submitted list are
                # deleted, which unlinks any dialogue segment bound to
                # them (FK SET NULL — the segment's own text survives).
                # Surface that at preview AND commit so the unlink is
                # never silent.
                from app.db.models import (
                    DialogueSegment, ScreenplayElement)
                keep = {el.get("id") for el in payload["elements"]
                        if el.get("id")}
                linked = session.execute(
                    select(DialogueSegment).where(
                        DialogueSegment.project_id == project.id,
                        DialogueSegment.element_id.isnot(None),
                        DialogueSegment.element_id.in_(
                            select(ScreenplayElement.id).where(
                                ScreenplayElement.screenplay_scene_id
                                == sps_row.id)),
                        DialogueSegment.status == "active")
                ).scalars().all()
                unlinking = [d for d in linked
                             if d.element_id not in keep]
                if unlinking:
                    warnings.append(
                        f"{len(unlinking)} dialogue segment(s) lose "
                        f"their screenplay-line link — segment text is "
                        f"kept, generated audio flags stale")
        if command_type == "screenplay_scene.delete":
            # A5-F2 — deleting the scene unlinks its segments entirely.
            from app.db.models import DialogueSegment
            n_seg = session.execute(
                select(func.count()).select_from(DialogueSegment).where(
                    DialogueSegment.project_id == project.id,
                    DialogueSegment.sp_scene_id == sps_row.id,
                    DialogueSegment.status == "active")
            ).scalar_one()
            if n_seg:
                warnings.append(
                    f"Deleting this scene unlinks {n_seg} dialogue "
                    f"segment(s) — segment text is kept, generated "
                    f"audio flags stale")
    if command_type in ("shotlist.scaffold", "shotlist.sync"):
        _get_screenplay(session, project, payload)
    if command_type == "entity.assets.link":
        for k in ("entity_type", "entity_id", "asset_id"):
            if not payload.get(k):
                raise CommandError(422, f"{k} is required")
        if payload["entity_type"] not in sb.ENTITY_ASSET_TYPES:
            raise CommandError(422, f"unsupported entity_type '{payload['entity_type']}'")
        if payload.get("role", "reference") not in sb.ENTITY_ASSET_ROLES:
            raise CommandError(422, f"unsupported role '{payload.get('role')}'")
        ent = session.get(sb.ENTITY_MODELS[payload["entity_type"]], payload["entity_id"])
        if ent is None or ent.project_id != project.id:
            raise CommandError(404, f"{payload['entity_type']} not found in this project")
        asset = session.get(Asset, payload["asset_id"])
        if asset is None or asset.project_id != project.id:
            raise CommandError(404, "asset not found in this project")
        # C3-D1 — visual roles must point at an image asset; the
        # byte-level safe-decode gate runs at commit (storage is not
        # reachable from preview validation).
        role = payload.get("role", "reference")
        if role in sb.ENTITY_ASSET_IMAGE_ROLES and asset.kind != "image":
            raise CommandError(
                422, f"role '{role}' requires an image asset "
                     f"(got kind '{asset.kind}')")
        _validate_reference_weight(payload.get("weight"))
        if payload.get("set_id"):
            try:
                rs = sb.get_refset(session, payload["set_id"], project.id)
            except KeyError:
                raise CommandError(404, "reference set not found in this project") from None
            if payload["entity_type"] != "character" or rs.character_id != payload["entity_id"]:
                raise CommandError(
                    422, "reference set does not belong to this entity")
    if command_type == "entity.assets.unlink":
        from app.db.models import EntityAssetLink
        link = session.get(EntityAssetLink, payload.get("link_id") or "")
        if link is None or link.project_id != project.id:
            raise CommandError(404, "link not found in this project")
    if command_type == "entity.assets.update":
        from app.db.models import EntityAssetLink
        link = session.get(EntityAssetLink, payload.get("link_id") or "")
        if link is None or link.project_id != project.id:
            raise CommandError(404, "link not found in this project")
        label = payload.get("label")
        if label is not None and len(label) > 200:
            raise CommandError(422, "label must be ≤ 200 characters")
        if "weight" in payload:
            _validate_reference_weight(payload["weight"], allow_none=True)
        if "set_id" in payload and payload["set_id"]:
            try:
                rs = sb.get_refset(session, payload["set_id"], project.id)
            except KeyError:
                raise CommandError(404, "reference set not found in this project") from None
            if link.entity_type != "character" or rs.character_id != link.entity_id:
                raise CommandError(
                    422, "reference set does not belong to this entity")
    if command_type == "entity.assets.reorder":
        from app.db.models import EntityAssetLink
        etype = payload.get("entity_type")
        if etype not in sb.ENTITY_ASSET_TYPES:
            raise CommandError(422, f"unsupported entity_type '{etype}'")
        ent = session.get(sb.ENTITY_MODELS[etype], payload.get("entity_id") or "")
        if ent is None or ent.project_id != project.id:
            raise CommandError(404, f"{etype} not found in this project")
        ids = payload.get("ordered_link_ids")
        if (not isinstance(ids, list) or not ids
                or not all(isinstance(i, str) for i in ids)):
            raise CommandError(422, "ordered_link_ids must be a non-empty "
                                    "list of link ids")
        existing = {
            l.id for l in session.execute(
                select(EntityAssetLink).where(
                    EntityAssetLink.project_id == project.id,
                    EntityAssetLink.entity_type == etype,
                    EntityAssetLink.entity_id == ent.id)).scalars()
        }
        if payload.get("set_id"):
            try:
                rs = sb.get_refset(session, payload["set_id"], project.id)
            except KeyError:
                raise CommandError(404, "reference set not found in this project") from None
            existing = {
                l.id for l in sb.set_members(session, rs.id, project.id)}
        if len(set(ids)) != len(ids) or set(ids) != existing:
            raise CommandError(422, "ordered_link_ids must be exactly the "
                                    "complete set of this entity's links")
    # ---- C4-A: character reference sets ----
    if command_type == "refset.create":
        if not (payload.get("name") or "").strip():
            raise CommandError(422, "name is required")
        if len(payload["name"].strip()) > 120:
            raise CommandError(422, "name must be ≤ 120 characters")
        try:
            sb.get_character(session, payload.get("character_id") or "",
                             project.id)
        except KeyError:
            raise CommandError(404, "character not found in this project") from None
        _validate_refset_seed(payload.get("seed"))
    if command_type == "refset.update":
        try:
            sb.get_refset(session, payload.get("set_id") or "", project.id)
        except KeyError:
            raise CommandError(404, "reference set not found in this project") from None
        if "name" in payload and not (payload["name"] or "").strip():
            raise CommandError(422, "name may not be empty")
        if "seed" in payload:
            _validate_refset_seed(payload["seed"])
    if command_type == "refset.delete":
        try:
            sb.get_refset(session, payload.get("set_id") or "", project.id)
        except KeyError:
            raise CommandError(404, "reference set not found in this project") from None
    parts = _entity_parts(command_type)
    if parts:
        etype, op = parts
        if op == "create" and not (payload.get("name") or "").strip():
            raise CommandError(422, f"{etype} name is required")
        if op in ("update", "archive", "unarchive", "revert"):
            try:
                bibles.get_entity(session, etype, payload.get(f"{etype}_id") or "", project.id)
            except KeyError:
                raise CommandError(404, f"{etype} not found in this project") from None
    if command_type.startswith("timeline."):
        _validate_timeline(session, project, command_type, payload)
    if command_type.startswith("anim.preset."):
        _validate_anim_preset(session, project, command_type, payload)
    if command_type.startswith("spatial.path."):
        _validate_spatial_path(session, project, command_type, payload)
    if command_type.startswith("spatial.template."):
        _validate_spatial_template(session, project, command_type,
                                   payload)
    if command_type.startswith("camera."):
        _validate_camera(session, project, command_type, payload)
    if command_type.startswith("camerafollow."):
        _validate_camerafollow(session, project, command_type, payload)
    if command_type.startswith("trackcamera."):
        _validate_trackcamera(session, project, command_type, payload)
    if command_type.startswith("track."):
        _validate_track(session, project, command_type, payload)
    if command_type.startswith("mask."):
        _validate_mask(session, project, command_type, payload)
    return warnings


def _validate_spatial_path(session: Session, project: Project,
                           command_type: str, payload: dict) -> None:
    """AVEP-3-I1 — shape + existence for the governed spatial-path
    library commands. Geometry deep validation runs inside
    spatial_store at commit so preview surfaces the same refusal."""
    from app.domain import spatial_store
    from app.domain import spatial as S
    allowed = {
        "spatial.path.create": {"name", "geometry"},
        "spatial.path.update": {"path_id", "name", "geometry",
                                "expected_path_revision"},
        "spatial.path.duplicate": {"path_id", "name"},
        "spatial.path.delete": {"path_id", "expected_path_revision"},
    }[command_type]
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    if command_type == "spatial.path.create":
        if not (payload.get("name") or "").strip():
            raise CommandError(422, "path name is required")
        if "geometry" not in payload:
            raise CommandError(422, "geometry is required")
        try:
            S.parse_path_geometry(payload["geometry"])
        except S.SpatialError as exc:
            raise CommandError(422, str(exc)) from exc
        return
    try:
        row = spatial_store._path_row(
            session, project.id, str(payload.get("path_id") or ""))
    except KeyError:
        raise CommandError(
            404, "spatial path not found in this project") from None
    pin = payload.get("expected_path_revision")
    if pin is not None:
        if not isinstance(pin, int) or isinstance(pin, bool):
            raise CommandError(
                422, "expected_path_revision must be an integer")
        if pin != row.revision:
            raise CommandError(
                422, "path revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
    if command_type == "spatial.path.update":
        if payload.get("geometry") is not None:
            try:
                S.parse_path_geometry(payload["geometry"])
            except S.SpatialError as exc:
                raise CommandError(422, str(exc)) from exc
        if payload.get("name") is None and payload.get("geometry") is None:
            raise CommandError(422, "nothing to update")


def _validate_spatial_template(session: Session, project: Project,
                               command_type: str, payload: dict) -> None:
    """AVEP-3-I2 — shape + existence + revision pin for the durable
    spatial-template library. Template-document deep validation runs
    inside spatial_templates at commit so preview surfaces the same
    refusal."""
    from app.domain import spatial_templates as st
    allowed = {
        "spatial.template.create": {"name", "description", "scope",
                                    "template", "provenance"},
        "spatial.template.update": {"template_id", "name",
                                    "description", "template",
                                    "expected_template_revision"},
        "spatial.template.duplicate": {"template_id", "name", "scope"},
        "spatial.template.delete": {"template_id",
                                    "expected_template_revision"},
    }[command_type]
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    if command_type == "spatial.template.create":
        if not (payload.get("name") or "").strip():
            raise CommandError(422, "template name is required")
        try:
            st.validate_template(payload.get("template"))
        except st.AnimStoreError as exc:
            raise CommandError(422, str(exc)) from exc
        return
    try:
        row = st._require_user_row(session, project.id,
                                 payload.get("template_id"))
    except st.AnimStoreError as exc:
        raise CommandError(422, str(exc)) from exc
    except KeyError:
        raise CommandError(
            404, "spatial template not found in this project") from None
    if command_type in ("spatial.template.update",
                        "spatial.template.delete"):
        pin = payload.get("expected_template_revision")
        if pin is not None:
            if not isinstance(pin, int) or isinstance(pin, bool):
                raise CommandError(
                    422, "expected_template_revision must be an "
                         "integer")
            if pin != row.revision:
                raise CommandError(
                    422, f"template revision conflict: expected {pin},"
                         f" current {row.revision} — refresh and "
                         "re-preview")
    if (command_type == "spatial.template.update"
            and payload.get("template") is not None):
        try:
            st.validate_template(payload["template"])
        except st.AnimStoreError as exc:
            raise CommandError(422, str(exc)) from exc


def _validate_camera(session: Session, project: Project,
                     command_type: str, payload: dict) -> None:
    """AVEP-3-I3 — shape + existence + revision pin for the governed
    camera library. Spec deep validation + op staging run inside
    camera_store so preview surfaces the identical refusal."""
    from app.domain import camera_store as cs
    from app.domain import camera as C
    allowed = {
        "camera.create": {"name", "spec", "enabled"},
        "camera.update": {"camera_id", "name", "spec", "enabled",
                          "expected_camera_revision"},
        "camera.duplicate": {"camera_id", "name"},
        "camera.delete": {"camera_id", "expected_camera_revision"},
        "camera.ops": {"camera_id", "expected_camera_revision",
                       "operations"},
    }[command_type]
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    if command_type == "camera.create":
        if not (payload.get("name") or "").strip():
            raise CommandError(422, "camera name is required")
        if payload.get("enabled") is not None and not isinstance(
                payload["enabled"], bool):
            raise CommandError(422, "enabled must be a boolean")
        try:
            C.validate_spec(payload.get("spec")
                            if payload.get("spec") is not None
                            else {"version": C.SCHEMA_VERSION})
        except C.CameraError as exc:
            raise CommandError(422, str(exc)) from exc
        return
    try:
        row = cs._camera_row(session, project.id,
                             str(payload.get("camera_id") or ""))
    except KeyError:
        raise CommandError(
            404, "camera not found in this project") from None
    pin = payload.get("expected_camera_revision")
    if pin is not None:
        if not isinstance(pin, int) or isinstance(pin, bool):
            raise CommandError(
                422, "expected_camera_revision must be an integer")
        if pin != row.revision:
            raise CommandError(
                422, "camera revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
    if command_type == "camera.update":
        if payload.get("spec") is not None:
            try:
                C.validate_spec(payload["spec"])
            except C.CameraError as exc:
                raise CommandError(422, str(exc)) from exc
        if payload.get("enabled") is not None and not isinstance(
                payload["enabled"], bool):
            raise CommandError(422, "enabled must be a boolean")
        if (payload.get("name") is None and payload.get("spec") is None
                and payload.get("enabled") is None):
            raise CommandError(422, "nothing to update")
    if command_type == "camera.ops":
        # The identical staged planner commit runs — a preview shows
        # the real refusal (and the staged effects).
        try:
            cs.plan_camera_ops(session, row,
                               payload.get("operations"))
        except cs.CameraStoreError as exc:
            raise CommandError(422, str(exc)) from exc


def _validate_camerafollow(session: Session, project: Project,
                           command_type: str, payload: dict) -> None:
    """AVEP-3-I4 — shape + existence + revision pin for the governed
    camera-follow library. Spec deep validation, target/path
    existence and op staging run inside camera_follow_store so
    preview surfaces the identical refusal."""
    from app.domain import camera_follow_store as cfs
    from app.domain import camera_store as cs
    from app.domain import camera_follow as F
    allowed = {
        "camerafollow.create": {"camera_id", "spec", "enabled"},
        "camerafollow.update": {"follow_id", "spec", "enabled",
                                "expected_follow_revision"},
        "camerafollow.duplicate": {"follow_id", "camera_id"},
        "camerafollow.delete": {"follow_id", "expected_follow_revision"},
        "camerafollow.ops": {"follow_id", "expected_follow_revision",
                             "operations"},
    }[command_type]
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    if command_type == "camerafollow.create":
        try:
            cam = cs._camera_row(session, project.id,
                                 str(payload.get("camera_id") or ""))
        except KeyError:
            raise CommandError(
                404, "camera not found in this project") from None
        if payload.get("enabled") is not None and not isinstance(
                payload["enabled"], bool):
            raise CommandError(422, "enabled must be a boolean")
        try:
            specd = F.validate_spec(
                payload.get("spec")
                if payload.get("spec") is not None
                else {"version": F.SCHEMA_VERSION})
        except F.FollowError as exc:
            raise CommandError(422, str(exc)) from exc
        try:
            cfs._check_target_clips(session, project.id, specd)
            if cfs._follow_for_camera(session, cam.id) is not None:
                raise CommandError(
                    422, f"camera '{cam.id}' already has a follow "
                         "configuration")
        except cfs.FollowStoreError as exc:
            raise CommandError(422, str(exc)) from exc
        return
    try:
        row = cfs._follow_row(session, project.id,
                              str(payload.get("follow_id") or ""))
    except KeyError:
        raise CommandError(
            404, "camera follow not found in this project") from None
    pin = payload.get("expected_follow_revision")
    if pin is not None:
        if not isinstance(pin, int) or isinstance(pin, bool):
            raise CommandError(
                422, "expected_follow_revision must be an integer")
        if pin != row.revision:
            raise CommandError(
                422, "follow revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
    if command_type == "camerafollow.duplicate":
        try:
            cam = cs._camera_row(session, project.id,
                                 str(payload.get("camera_id") or ""))
        except KeyError:
            raise CommandError(
                404, "target camera not found in this project"
            ) from None
        if cfs._follow_for_camera(session, cam.id) is not None:
            raise CommandError(
                422, f"camera '{cam.id}' already has a follow "
                     "configuration")
    if command_type == "camerafollow.update":
        if payload.get("spec") is not None:
            try:
                cfs._check_target_clips(
                    session, project.id,
                    F.validate_spec(payload["spec"]))
            except (F.FollowError, cfs.FollowStoreError) as exc:
                raise CommandError(422, str(exc)) from exc
        if payload.get("enabled") is not None and not isinstance(
                payload["enabled"], bool):
            raise CommandError(422, "enabled must be a boolean")
        if payload.get("spec") is None and payload.get("enabled") is None:
            raise CommandError(422, "nothing to update")
    if command_type == "camerafollow.ops":
        try:
            cfs.plan_follow_ops(session, row,
                                payload.get("operations"))
        except cfs.FollowStoreError as exc:
            raise CommandError(422, str(exc)) from exc


def _validate_trackcamera(session: Session, project: Project,
                          command_type: str, payload: dict) -> None:
    """AVEP-4-I3 — shape + existence + revision pin for the governed
    tracking-camera binding library. Spec deep validation, track/clip
    existence and op staging run inside track_camera_store so preview
    surfaces the identical refusal."""
    from app.domain import track_camera_store as tcs
    from app.domain import camera_store as cs
    from app.domain import track_camera as TC
    allowed = {
        "trackcamera.create": {"camera_id", "timeline_id", "spec",
                               "enabled"},
        "trackcamera.update": {"binding_id", "spec", "enabled",
                               "timeline_id",
                               "expected_binding_revision"},
        "trackcamera.duplicate": {"binding_id", "camera_id"},
        "trackcamera.delete": {"binding_id",
                               "expected_binding_revision"},
        "trackcamera.ops": {"binding_id", "expected_binding_revision",
                            "operations"},
    }[command_type]
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    if command_type == "trackcamera.create":
        try:
            cam = cs._camera_row(session, project.id,
                                 str(payload.get("camera_id") or ""))
        except KeyError:
            raise CommandError(
                404, "camera not found in this project") from None
        if payload.get("enabled") is not None and not isinstance(
                payload["enabled"], bool):
            raise CommandError(422, "enabled must be a boolean")
        try:
            specd = TC.validate_spec(
                payload.get("spec")
                if payload.get("spec") is not None
                else {"version": TC.SCHEMA_VERSION})
        except TC.TrackCameraError as exc:
            raise CommandError(422, str(exc)) from exc
        try:
            if payload.get("timeline_id") is not None:
                tcs._check_timeline(session, project.id,
                                    payload["timeline_id"])
            tcs._check_target_refs(session, project.id, specd)
            if tcs._binding_for_camera(session, cam.id) is not None:
                raise CommandError(
                    422, f"camera '{cam.id}' already has a tracking-"
                         "camera binding")
            if tcs.follow_conflicts_enable(session, cam.id):
                raise CommandError(
                    422, f"camera '{cam.id}' has an enabled camera "
                         "follow — disable it before enabling a "
                         "tracking-camera binding")
        except tcs.TrackCameraStoreError as exc:
            raise CommandError(422, str(exc)) from exc
        return
    try:
        row = tcs._binding_row(session, project.id,
                               str(payload.get("binding_id") or ""))
    except KeyError:
        raise CommandError(
            404, "tracking-camera binding not found in this project"
        ) from None
    pin = payload.get("expected_binding_revision")
    if pin is not None:
        if not isinstance(pin, int) or isinstance(pin, bool):
            raise CommandError(
                422, "expected_binding_revision must be an integer")
        if pin != row.revision:
            raise CommandError(
                422, "binding revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
    if command_type == "trackcamera.duplicate":
        try:
            cam = cs._camera_row(session, project.id,
                                 str(payload.get("camera_id") or ""))
        except KeyError:
            raise CommandError(
                404, "target camera not found in this project"
            ) from None
        if tcs._binding_for_camera(session, cam.id) is not None:
            raise CommandError(
                422, f"camera '{cam.id}' already has a tracking-"
                     "camera binding")
    if command_type == "trackcamera.update":
        if payload.get("spec") is not None:
            try:
                tcs._check_target_refs(
                    session, project.id,
                    TC.validate_spec(payload["spec"]))
            except (TC.TrackCameraError,
                    tcs.TrackCameraStoreError) as exc:
                raise CommandError(422, str(exc)) from exc
        if payload.get("enabled") is not None and not isinstance(
                payload["enabled"], bool):
            raise CommandError(422, "enabled must be a boolean")
        tl = payload.get("timeline_id")
        if tl is not None:
            if not isinstance(tl, str):
                raise CommandError(
                    422, "timeline_id must be a string")
            try:
                tcs._check_timeline(session, project.id, tl)
            except tcs.TrackCameraStoreError as exc:
                raise CommandError(422, str(exc)) from exc
        if (payload.get("spec") is None and payload.get("enabled") is None
                and "timeline_id" not in payload):
            raise CommandError(422, "nothing to update")
    if command_type == "trackcamera.ops":
        try:
            tcs.plan_binding_ops(session, row,
                                 payload.get("operations"))
        except tcs.TrackCameraStoreError as exc:
            raise CommandError(422, str(exc)) from exc


def _validate_track(session: Session, project: Project,
                    command_type: str, payload: dict) -> None:
    """AVEP-4-I1 — shape + existence + revision pin + run admission
    for the governed tracking surface. Contract deep validation and
    op staging run inside tracking_store so preview surfaces the
    identical refusal."""
    from app.domain import tracking as T
    from app.domain import tracking_store as ts
    allowed = {
        "track.create": {"kind", "source_asset_id", "clip_id",
                         "timeline_id", "anchor", "method", "name",
                         "enabled"},
        "track.update": {"track_id", "method", "name", "enabled",
                         "expected_track_revision"},
        "track.duplicate": {"track_id", "name"},
        "track.delete": {"track_id", "expected_track_revision"},
        "track.ops": {"track_id", "expected_track_revision",
                      "operations"},
        "track.run": {"track_ids", "from_frame", "to_frame",
                      "direction", "expected_revisions"},
        "track.retrack": {"track_id", "from_frame", "to_frame",
                          "direction", "expected_track_revision"},
        "track.results.apply": {"track_id", "job_id",
                                "expected_track_revision",
                                "proposal_sha256"},
    }[command_type]
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    if command_type == "track.create":
        if payload.get("kind") not in T.TRACK_KINDS:
            raise CommandError(
                422, "kind must be one of " + ", ".join(T.TRACK_KINDS))
        if payload.get("enabled") is not None and not isinstance(
                payload["enabled"], bool):
            raise CommandError(422, "enabled must be a boolean")
        if payload.get("method") is not None:
            try:
                T.validate_method(payload["method"])
            except T.TrackError as exc:
                raise CommandError(422, str(exc)) from exc
        # Source/clip/anchor resolution runs at commit too — preview
        # must surface the identical refusal, so resolve here.
        try:
            _asset, source, _c, _t = ts._resolve_source(
                session, project.id,
                str(payload.get("source_asset_id") or ""),
                payload.get("clip_id"), payload.get("timeline_id"))
            anchor = payload.get("anchor")
            if not isinstance(anchor, dict) \
                    or anchor.get("frame") is None:
                ts._fail("anchor must be {frame, point|rect} — the "
                         "tracking identity is undefined without it")
            T._int(anchor.get("frame"), "anchor.frame", 0,
                   source["frames"])
            T.geometry_of(payload["kind"], anchor,
                          source["width"], source["height"])
            from app.db.models import TrackingTrack
            count = session.execute(
                select(func.count(TrackingTrack.id)).where(
                    TrackingTrack.project_id == project.id)).scalar()
            if int(count or 0) >= T.MAX_TRACKS_PER_PROJECT:
                ts._fail(f"at most {T.MAX_TRACKS_PER_PROJECT} tracks "
                         "per project — archive an existing track "
                         "before creating another")
        except (ts.TrackStoreError, T.TrackError) as exc:
            raise CommandError(422, str(exc)) from exc
        return
    if command_type == "track.run":
        ids = payload.get("track_ids")
        if not isinstance(ids, list) or not ids:
            raise CommandError(422, "track_ids must be a non-empty list")
        if len(ids) > T.MAX_TARGETS_PER_JOB:
            raise CommandError(
                422, f"at most {T.MAX_TARGETS_PER_JOB} targets per "
                     f"tracking job (got {len(ids)})")
        _validate_track_run(session, project, payload, ids)
        return
    try:
        row = ts._track_row(session, project.id,
                            str(payload.get("track_id") or ""))
    except KeyError:
        raise CommandError(
            404, "track not found in this project") from None
    pin = payload.get("expected_track_revision")
    if pin is not None:
        if not isinstance(pin, int) or isinstance(pin, bool):
            raise CommandError(
                422, "expected_track_revision must be an integer")
        if pin != row.revision:
            raise CommandError(
                422, "track revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
    if command_type == "track.retrack":
        if payload.get("from_frame") is None \
                or payload.get("to_frame") is None:
            raise CommandError(
                422, "retrack needs an explicit from_frame/to_frame "
                     "interval — bounding the recompute is mandatory")
        _validate_track_run(session, project, payload, [row.id])
        return
    if command_type == "track.update":
        if payload.get("method") is not None:
            try:
                T.validate_method(payload["method"])
            except T.TrackError as exc:
                raise CommandError(422, str(exc)) from exc
        if payload.get("enabled") is not None and not isinstance(
                payload["enabled"], bool):
            raise CommandError(422, "enabled must be a boolean")
        if (payload.get("method") is None and payload.get("name") is None
                and payload.get("enabled") is None):
            raise CommandError(422, "nothing to update")
    if command_type == "track.ops":
        try:
            ts.plan_track_ops(session, row, payload.get("operations"))
        except ts.TrackStoreError as exc:
            raise CommandError(422, str(exc)) from exc
    if command_type == "track.results.apply":
        if not payload.get("job_id"):
            raise CommandError(422, "job_id is required")
        # The identical refusal matrix apply_track_results runs —
        # preview surfaces stale/malformed proposals before approval.
        try:
            ts._precheck_apply(session, row,
                               str(payload["job_id"]),
                               payload.get("proposal_sha256"))
        except ts.TrackStoreError as exc:
            raise CommandError(422, str(exc)) from exc


def _validate_mask(session: Session, project: Project,
                   command_type: str, payload: dict) -> None:
    """AVEP-4-I2 — shape + existence checks for mask.*; the full
    document validation and op staging run inside mask_store so
    preview surfaces the identical refusal."""
    from app.domain import mask as M
    from app.domain import mask_store as ms
    allowed = {
        "mask.create": {"clip_id", "shape", "name", "position",
                        "enabled", "opacity", "feather", "expansion",
                        "inverted", "op", "animation", "binding"},
        "mask.update": {"mask_id", "name", "enabled", "shape",
                        "opacity", "feather", "expansion", "inverted",
                        "op", "animation", "binding",
                        "expected_mask_revision"},
        "mask.duplicate": {"mask_id", "name"},
        "mask.delete": {"mask_id", "expected_mask_revision"},
        "mask.reorder": {"clip_id", "mask_ids"},
        "mask.ops": {"mask_id", "expected_mask_revision",
                     "operations"},
    }[command_type]
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    if command_type == "mask.create":
        clip_id = str(payload.get("clip_id") or "")
        try:
            clip = ms._clip_row(session, project.id, clip_id)
        except ms.MaskStoreError as exc:
            raise CommandError(422, str(exc)) from exc
        if payload.get("shape") is None:
            raise CommandError(422, "mask.create requires shape")
        try:
            doc = {"shape": payload["shape"]}
            for f in ("opacity", "feather", "expansion", "inverted",
                      "op", "animation", "binding"):
                if payload.get(f) is not None:
                    doc[f] = payload[f]
            doc["contract"] = M.MASK_CONTRACT
            doc["id"] = "preview"
            M.validate_mask_doc(doc)
        except M.MaskError as exc:
            raise CommandError(422, str(exc)) from exc
        if payload.get("enabled") is not None and not isinstance(
                payload["enabled"], bool):
            raise CommandError(422, "enabled must be a boolean")
        if payload.get("position") is not None:
            p = payload["position"]
            if not isinstance(p, int) or isinstance(p, bool) or p < 0:
                raise CommandError(
                    422, "position must be a non-negative integer")
        count = len(ms.stack_rows(session, clip.id))
        if count >= M.MAX_MASKS_PER_CLIP:
            raise CommandError(
                422, f"at most {M.MAX_MASKS_PER_CLIP} masks per clip")
        return
    if command_type == "mask.reorder":
        clip_id = str(payload.get("clip_id") or "")
        try:
            ms._clip_row(session, project.id, clip_id)
        except ms.MaskStoreError as exc:
            raise CommandError(422, str(exc)) from exc
        ids = payload.get("mask_ids")
        if not isinstance(ids, list) or not all(
                isinstance(x, str) for x in ids):
            raise CommandError(
                422, "mask_ids must be a list of mask ids")
        rows = ms.stack_rows(session, clip_id)
        if sorted(ids) != sorted(r.id for r in rows):
            raise CommandError(
                422, "mask_ids must be exactly the clip's current "
                     "stack membership")
        return
    try:
        row = ms._mask_row(session, project.id,
                           str(payload.get("mask_id") or ""))
    except KeyError:
        raise CommandError(
            404, "mask not found in this project") from None
    pin = payload.get("expected_mask_revision")
    if pin is not None:
        if not isinstance(pin, int) or isinstance(pin, bool):
            raise CommandError(
                422, "expected_mask_revision must be an integer")
        if pin != row.revision:
            raise CommandError(
                422, "mask revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
    if command_type == "mask.update":
        fields = ("shape", "opacity", "feather", "expansion",
                  "inverted", "op", "animation", "binding", "name",
                  "enabled")
        if not any(payload.get(f) is not None for f in fields):
            raise CommandError(422, "nothing to update")
        doc = dict(ms._spec_meta(row))
        for f in ("shape", "opacity", "feather", "expansion",
                  "inverted", "op", "animation", "binding"):
            if payload.get(f) is not None:
                doc[f] = payload[f]
        if payload.get("name") is not None:
            doc["name"] = str(payload["name"])[:120]
        doc["id"] = row.id
        doc["contract"] = M.MASK_CONTRACT
        try:
            M.validate_mask_doc(doc)
        except M.MaskError as exc:
            raise CommandError(422, str(exc)) from exc
    if command_type == "mask.ops":
        try:
            ms.plan_mask_ops(session, row, payload.get("operations"))
        except ms.MaskStoreError as exc:
            raise CommandError(422, str(exc)) from exc


def _validate_track_run(session: Session, project: Project,
                        payload: dict, track_ids: list[str]) -> None:
    """Shared admission for track.run/track.retrack — the same
    refusal matrix the job applies, at approval time: interval shape
    + bounds, per-track existence/revision pins, common-source rule,
    aggregate in-flight bound."""
    from app.domain import tracking as T
    from app.domain import tracking_store as ts
    rows = []
    src_asset = None
    for tid in track_ids:
        try:
            r = ts._track_row(session, project.id, str(tid or ""))
        except KeyError:
            raise CommandError(
                404, f"track '{tid}' not found in this project"
            ) from None
        if src_asset is None:
            src_asset = r.source_asset_id
        elif r.source_asset_id != src_asset:
            raise CommandError(
                422, "a tracking job's targets must share one pinned "
                     "source — multi-source runs split into separate "
                     "jobs")
        rows.append(r)
    pins = payload.get("expected_revisions")
    if pins is not None:
        if not isinstance(pins, dict):
            raise CommandError(
                422, "expected_revisions must be {track_id: revision}")
        for r in rows:
            want = pins.get(r.id)
            if want is not None and want != r.revision:
                raise CommandError(
                    422, f"track '{r.id}' revision conflict: expected "
                         f"{want}, current {r.revision} — refresh and "
                         "re-preview")
    direction = payload.get("direction")
    if direction is None:
        direction = 0
    if direction not in (0, 1, -1, "both", "forward", "backward"):
        raise CommandError(
            422, "direction must be both|forward|backward "
                 "(or 0|1|-1)")
    first = rows[0]
    meta = ts._spec_meta(first)
    src = meta.get("source") or {}
    sframes = int(src.get("frames") or 0)
    anchor = meta.get("anchor") or {}
    af = anchor.get("frame")
    aframe = int(af) if af is not None else -1
    ff, tf = payload.get("from_frame"), payload.get("to_frame")
    if ff is None and tf is None:
        # Whole-source run from the anchor outward — the declared
        # interval becomes [0, frames]; the job tracks
        # forward-then-backward from the anchor.
        ff, tf = 0, sframes
    try:
        f0 = T._int(ff, "from_frame", 0, sframes)
        f1 = T._int(tf, "to_frame", 0, sframes)
    except T.TrackError as exc:
        raise CommandError(422, str(exc)) from exc
    if f1 <= f0:
        raise CommandError(422, "to_frame must be greater than "
                                "from_frame")
    if f1 - f0 > T.MAX_JOB_FRAMES:
        raise CommandError(
            422, f"a tracking interval covers at most "
                 f"{T.MAX_JOB_FRAMES} frames — request a smaller "
                 "interval")
    fwd = direction in (0, 1, "both", "forward")
    bwd = direction in (0, -1, "both", "backward")
    if fwd and not (f0 <= aframe < f1):
        raise CommandError(
            422, "forward tracking needs the anchor inside "
                 "[from_frame, to_frame)")
    if bwd and not (f0 <= aframe <= f1):
        raise CommandError(
            422, "backward tracking needs the anchor inside "
                 "[from_frame, to_frame]")
    # Aggregate in-flight bound — the same pattern preview.render
    # uses for its queued/work bounds.
    from app.db.models import GenerationJob
    in_flight = len(session.execute(
        select(GenerationJob.id).where(
            GenerationJob.project_id == project.id,
            GenerationJob.adapter_id == "ops.track.run",
            GenerationJob.status.in_(
                ("queued", "running", "pending")))).scalars().all())
    if in_flight >= T.MAX_QUEUED_TRACK_JOBS:
        raise CommandError(
            409, f"{in_flight} tracking jobs already queued/running "
                 f"— the per-project bound is "
                 f"{T.MAX_QUEUED_TRACK_JOBS}")


def _validate_anim_preset(session: Session, project: Project,
                          command_type: str, payload: dict) -> None:
    """AVEP-2-I4 — shape checks + existence for the governed preset
    library commands. Template/capture deep validation runs inside
    anim_presets at commit so preview surfaces the same refusal."""
    from app.domain import anim_presets as ap
    from app.domain.anim_store import AnimStoreError
    pid = payload.get("preset_id")
    if command_type in ("anim.preset.update", "anim.preset.delete",
                        "anim.preset.favorite"):
        if pid and str(pid).startswith("builtin."):
            if command_type == "anim.preset.favorite":
                if pid not in ap.BUILTIN_BY_ID:
                    raise CommandError(
                        404, "preset not found in this project") from None
                return
            raise CommandError(
                422, f"'{pid}' is a built-in preset — built-ins are "
                     "immutable; duplicate it into your library to "
                     "edit")
        try:
            ap._require_user_row(session, project.id, pid)
        except KeyError:
            raise CommandError(
                404, "preset not found in this project") from None
        except AnimStoreError as exc:
            raise CommandError(422, str(exc)) from exc
    if command_type == "anim.preset.duplicate":
        try:
            ap.get_preset(session, project.id, str(pid or ""))
        except KeyError:
            raise CommandError(
                404, "preset not found in this project") from None


def _validate_timeline(session: Session, project: Project,
                       command_type: str, payload: dict) -> None:
    """C5-A — shape checks + existence. Deep trim/duplicate checks run
    at commit inside _commit_timeline against the pinned geometry."""
    from app.domain import timeline as tld
    if command_type == "timeline.create":
        if not (payload.get("name") or "").strip():
            raise CommandError(422, "timeline name is required")
        try:
            tld._check_fps(payload.get("fps_num", 24),
                           payload.get("fps_den", 1))
        except tld.TimelineError as exc:
            raise CommandError(422, str(exc)) from exc
        return
    tl = _get_timeline(session, project, payload)
    if command_type == "timeline.clip.insert":
        if not payload.get("asset_id"):
            raise CommandError(422, "asset_id is required")
        # Run the same read-only resolution the commit path runs so a
        # preview surfaces the real refusal, not a surprise at commit.
        try:
            asset, ver, geo = tld.resolve_clip_source(
                session, project.id, payload["asset_id"],
                payload.get("version_id"))
            src = geo["frames"]
            i = payload.get("in_frame")
            o = payload.get("out_frame")
            if i is not None:
                tld._check_int(i, "in_frame", 0, src - 1)
            if o is not None:
                tld._check_int(o, "out_frame", 1, src)
            if (i if i is not None else 0) >= (o if o is not None else src):
                raise tld.TimelineError("in_frame must be before out_frame")
            if payload.get("position") is not None:
                tld._check_int(payload["position"], "position", 0,
                               len(tld.list_clips(session, tl.id)))
            if tl.status != "active":
                raise tld.TimelineError("timeline is archived")
            if not payload.get("allow_duplicate") and any(
                    c.source_asset_id == asset.id
                    and c.source_version_id == ver.id
                    for c in tld.list_clips(session, tl.id)):
                raise tld.TimelineError(
                    "this source is already on the timeline — "
                    "pass allow_duplicate to repeat it intentionally")
            if payload.get("shot_id") is not None:
                shot = session.get(Shot, payload["shot_id"])
                if shot is None or shot.project_id != project.id:
                    raise tld.TimelineError(
                        "shot not found in this project")
            if payload.get("scene_id") is not None:
                scene = session.get(Scene, payload["scene_id"])
                if scene is None or scene.project_id != project.id:
                    raise tld.TimelineError(
                        "scene not found in this project")
        except tld.TimelineError as exc:
            raise CommandError(422, str(exc)) from exc
        except KeyError as exc:
            raise CommandError(404, str(exc).strip("'")) from None
        if payload.get("track_id") is not None:
            try:
                trk = tld.get_track(session, tl, payload["track_id"])
            except KeyError:
                raise CommandError(
                    404, "track not found on this timeline") from None
        else:
            trk = tld.first_video_track(session, tl.id)
        try:
            if trk is not None:
                tld.check_track_asset_kind(trk, asset)
        except tld.TimelineError as exc:
            raise CommandError(422, str(exc)) from exc
        if payload.get("start_frames") is not None:
            try:
                tld._check_int(payload["start_frames"], "start_frames",
                               0, 1 << 30)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        if payload.get("ripple_scope") is not None:
            try:
                tld._check_ripple_scope(payload["ripple_scope"])
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
    elif command_type == "timeline.clip.place":
        # N1-A — explicit-lane placement; same checks as insert plus a
        # required start_frames (that's what makes it 'place').
        if not payload.get("asset_id"):
            raise CommandError(422, "asset_id is required")
        if payload.get("start_frames") is None:
            raise CommandError(422, "start_frames is required")
        try:
            asset, _ver, _geo = tld.resolve_clip_source(
                session, project.id, payload["asset_id"],
                payload.get("version_id"))
            tld._check_int(payload["start_frames"], "start_frames",
                           0, 1 << 30)
            trk = (tld.get_track(session, tl, payload["track_id"])
                   if payload.get("track_id") is not None
                   else tld.first_video_track(session, tl.id))
            if trk is not None:
                tld.check_track_asset_kind(trk, asset)
            if payload.get("ripple_scope") is not None:
                tld._check_ripple_scope(payload["ripple_scope"])
        except tld.TimelineError as exc:
            raise CommandError(422, str(exc)) from exc
        except KeyError as exc:
            raise CommandError(404, str(exc).strip("'")) from None
    elif command_type in ("timeline.clip.remove", "timeline.clip.move",
                          "timeline.clip.trim", "timeline.clip.split",
                          "timeline.clip.gain", "timeline.clip.fade",
                          "timeline.clip.automation",
                          "timeline.clip.duplicate"):
        if not payload.get("clip_id"):
            raise CommandError(422, "clip_id is required")
        if command_type == "timeline.clip.gain":
            if "gain_db" not in payload:
                raise CommandError(422, "gain_db is required")
            try:
                tld.check_gain_db(payload["gain_db"])
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        if command_type == "timeline.clip.fade":
            try:
                for f in ("fade_in_units", "fade_out_units"):
                    if f in payload:
                        tld._check_int(payload[f], f, 0, 1 << 40)
                for f in ("fade_in_curve", "fade_out_curve"):
                    if f in payload:
                        tld.check_fade_curve(payload[f], f)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        if command_type == "timeline.clip.automation":
            if not isinstance(payload.get("points"), list):
                raise CommandError(422, "points must be a list")
            if (payload.get("interp") is not None
                    and payload["interp"]
                    not in tld.AUTOMATION_INTERPS):
                raise CommandError(
                    422, "interp must be one of "
                    + ", ".join(tld.AUTOMATION_INTERPS))
    elif command_type in ("timeline.crossfade.set",
                          "timeline.crossfade.clear"):
        if command_type == "timeline.crossfade.set":
            for f in ("out_clip_id", "in_clip_id"):
                if not payload.get(f):
                    raise CommandError(422, f"{f} is required")
            try:
                tld._check_int(payload.get("tl_start"), "tl_start",
                               0, 1 << 30)
                tld._check_int(payload.get("tl_frames"), "tl_frames",
                               1, 1 << 30)
                tld.check_fade_curve(payload.get("curve")
                                     if payload.get("curve") is not None
                                     else "equal_power")
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        else:
            if not payload.get("crossfade_id"):
                raise CommandError(422, "crossfade_id is required")
        if command_type == "timeline.clip.split":
            if payload.get("at_frame") is None:
                raise CommandError(422, "at_frame is required")
            try:
                tld._check_int(payload["at_frame"], "at_frame",
                               0, 1 << 30)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        if command_type == "timeline.clip.move":
            try:
                if payload.get("to_track_id") is not None:
                    tld.get_track(session, tl, payload["to_track_id"])
                if payload.get("start_frames") is not None:
                    tld._check_int(payload["start_frames"],
                                   "start_frames", 0, 1 << 30)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
            except KeyError:
                raise CommandError(
                    404, "track not found on this timeline") from None
        if payload.get("ripple_scope") is not None:
            try:
                tld._check_ripple_scope(payload["ripple_scope"])
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
    elif command_type in ("timeline.gap.close", "timeline.gap.insert"):
        if payload.get("track_id") is None:
            raise CommandError(422, "track_id is required")
        if payload.get("at_frame") is None:
            raise CommandError(422, "at_frame is required")
        try:
            tld.get_track(session, tl, payload["track_id"])
            tld._check_int(payload["at_frame"], "at_frame", 0, 1 << 30)
            if command_type == "timeline.gap.insert":
                tld._check_int(payload.get("frames"), "frames",
                               1, 1 << 30)
        except tld.TimelineError as exc:
            raise CommandError(422, str(exc)) from exc
        except KeyError:
            raise CommandError(
                404, "track not found on this timeline") from None
    elif command_type in ("timeline.track.add", "timeline.track.update",
                          "timeline.track.reorder",
                          "timeline.track.remove",
                          "timeline.track.automation"):
        if command_type == "timeline.track.add":
            kind = payload.get("kind", "video")
            if kind not in tld.TRACK_KINDS:
                raise CommandError(
                    422, "track kind must be one of "
                    + ", ".join(tld.TRACK_KINDS))
        else:
            try:
                tld.get_track(session, tl, payload.get("track_id") or "")
            except KeyError:
                raise CommandError(
                    404, "track not found on this timeline") from None
            if command_type == "timeline.track.automation":
                if not isinstance(payload.get("points"), list):
                    raise CommandError(422, "points must be a list")
                if (payload.get("interp") is not None
                        and payload["interp"]
                        not in tld.AUTOMATION_INTERPS):
                    raise CommandError(
                        422, "interp must be one of "
                        + ", ".join(tld.AUTOMATION_INTERPS))
            if command_type == "timeline.track.reorder":
                try:
                    tld._check_int(payload.get("to_position"),
                                   "to_position", 0,
                                   len(tld.list_tracks(session, tl.id)) - 1)
                except tld.TimelineError as exc:
                    raise CommandError(422, str(exc)) from exc
    elif command_type == "timeline.revert":
        if payload.get("to_revision") is None:
            raise CommandError(422, "to_revision is required")
    elif command_type in ("timeline.undo", "timeline.redo"):
        tip = (tld.undo_tip(tl) if command_type == "timeline.undo"
               else tld.redo_tip(tl))
        if not tip:
            raise CommandError(422, f"nothing to {command_type[9:]}")
    elif command_type == "timeline.update":
        fields = {f: payload[f] for f in ("fps_num", "fps_den")
                  if f in payload}
        if fields:
            try:
                tld._check_fps(fields.get("fps_num", tl.fps_num),
                               fields.get("fps_den", tl.fps_den))
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
    elif command_type == "timeline.export":
        from app.domain import timeline_export as tx
        if payload.get("profile", "source") not in tx.PROFILES:
            raise CommandError(
                422, "export profile must be one of "
                + ", ".join(sorted(tx.PROFILES)))
        crf = payload.get("crf", tx.CRF_DEFAULT)
        if (not isinstance(crf, int) or isinstance(crf, bool)
                or not (tx.CRF_MIN <= crf <= tx.CRF_MAX)):
            raise CommandError(
                422, f"crf must be an integer {tx.CRF_MIN}..{tx.CRF_MAX}")
    elif command_type == "timeline.preview.render":
        # P-4 — the same refusal matrix the job applies runs at
        # approval: interval shape, per-segment frame bound, profile,
        # archived-timeline refusal. Refuse here, never silently at
        # execution.
        from app.domain import preview as pvd
        if tl.status != "active":
            raise CommandError(422, "timeline is archived")
        prof = payload.get("profile") or pvd.DEFAULT_PROFILE
        if prof not in pvd.PROFILES:
            raise CommandError(
                422, "profile must be one of "
                     + ", ".join(sorted(pvd.PROFILES)))
        try:
            tld._check_int(payload.get("start_frame"), "start_frame",
                           0, 1 << 30)
            tld._check_int(payload.get("end_frame"), "end_frame",
                           1, 1 << 30)
        except tld.TimelineError as exc:
            raise CommandError(422, str(exc)) from exc
        if payload["end_frame"] <= payload["start_frame"]:
            raise CommandError(
                422, "end_frame must be greater than start_frame")
        if (payload["end_frame"] - payload["start_frame"]
                > pvd.MAX_SEGMENT_FRAMES):
            raise CommandError(
                422, f"a segment covers at most "
                     f"{pvd.MAX_SEGMENT_FRAMES} frames — request a "
                     "smaller interval")
        try:
            edl = pvd.edl_for(session, tl)
        except tld.TimelineError as exc:
            raise CommandError(422, str(exc)) from exc
        reasons = pvd.admission(
            edl, payload["start_frame"], payload["end_frame"])
        if reasons:
            raise CommandError(422, "; ".join(reasons))
        in_flight = pvd.in_flight_count(session, project.id)
        if in_flight >= pvd.MAX_QUEUED_JOBS:
            raise CommandError(
                409, f"{in_flight} preview jobs already queued/running "
                     f"— the per-project bound is {pvd.MAX_QUEUED_JOBS}")
        pend = pvd.pending_frames(session, project.id)
        if pend + (payload["end_frame"] - payload["start_frame"]) \
                > pvd.MAX_PENDING_FRAMES:
            raise CommandError(
                409, f"{pend} preview frames already queued — the "
                     f"aggregate bound is {pvd.MAX_PENDING_FRAMES}")
    elif command_type == "timeline.preview.clear":
        pass  # existence resolved above; rows resolved at commit
    elif command_type in ANIM_COMMAND_TYPES:
        # I3 — strict payload fields + the identical staged planner the
        # commit path runs, so a preview shows the real refusal.
        if tl.status != "active":
            raise CommandError(422, "timeline is archived")
        _plan_anim(session, project, command_type, payload)
    elif command_type in TIMELINE_SPATIAL_COMMANDS:
        # AVEP-3-I1 — strict payload fields + the identical staged
        # planner the commit path runs (bind/unbind validate the
        # same shapes they would write).
        if tl.status != "active":
            raise CommandError(422, "timeline is archived")
        _plan_spatial(session, project, command_type, payload)
    elif command_type in TIMELINE_COMPOSITE_COMMANDS:
        # AVEP-4-I5 — strict payload fields + the identical layer
        # planner commit runs (locked/matte/DAG refusals included).
        if tl.status != "active":
            raise CommandError(422, "timeline is archived")
        _plan_composite(session, project, command_type, payload)
    elif command_type in TIMELINE_CAMERA_COMMANDS:
        # AVEP-3-I3 — strict payload fields + the identical scope/
        # camera resolution the commit path runs.
        if tl.status != "active":
            raise CommandError(422, "timeline is archived")
        _plan_camera_assign(session, project, command_type, payload)


def _get_timeline(session: Session, project: Project, payload: dict):
    from app.domain import timeline as tld
    try:
        return tld.get_timeline(
            session, project.id, payload.get("timeline_id") or "")
    except KeyError:
        raise CommandError(404, "timeline not found in this project") from None


# I3 — envelope fields every animation-editing command may carry.
_ANIM_ENVELOPE = frozenset({"timeline_id", "expected_timeline"})


def _anim_ops_for(command_type: str, payload: dict) -> list[dict]:
    """Translate an I3 command payload into staged-op form (the same
    normalized surface ``timeline.anim.batch`` elements use)."""
    from app.domain import anim_store
    if command_type == "timeline.anim.batch":
        ops = payload.get("operations")
        if not isinstance(ops, list) or not ops:
            raise CommandError(422, "operations must be a non-empty list")
        if len(ops) > anim_store.BATCH_MAX_OPS:
            raise CommandError(
                422, f"at most {anim_store.BATCH_MAX_OPS} operations "
                     f"per batch (got {len(ops)})")
        if set(payload) - _ANIM_ENVELOPE - {"operations"}:
            raise CommandError(422, "unknown payload field(s) on batch")
        return ops
    op = ANIM_EDIT_COMMANDS[command_type]
    allowed = anim_store._OP_FIELDS[op] - {"op"} | _ANIM_ENVELOPE
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    o = {"op": op, "clip_id": payload.get("clip_id")}
    for f in anim_store._OP_FIELDS[op] - {"op", "clip_id"}:
        if f in payload:
            o[f] = payload[f]
    return [o]


def _plan_anim(session: Session, project: Project,
               command_type: str, payload: dict) -> dict:
    """Run the shared staged planner — read-only; surfaces the real
    refusal at preview exactly as commit would."""
    from app.domain import anim_store
    tl = _get_timeline(session, project, payload)
    try:
        return anim_store.plan_ops(
            session, tl, _anim_ops_for(command_type, payload))
    except anim_store.AnimStoreError as exc:
        raise CommandError(422, str(exc)) from exc
    except KeyError:
        raise CommandError(
            404, "clip not found on this timeline") from None


# AVEP-3-I1 — envelope fields the timeline.spatial.* commands may carry.
_SPATIAL_ENVELOPE = frozenset({"timeline_id", "clip_id",
                               "expected_timeline"})
_SPATIAL_BIND_FIELDS = _SPATIAL_ENVELOPE | frozenset(
    {"path_id", "enabled", "mode", "direction", "orientation",
     "orientation_offset_deg", "time_domain", "static_progress"})


def _plan_spatial(session: Session, project: Project,
                  command_type: str, payload: dict) -> dict:
    """Validate payload shape + resolve the target clip/path —
    read-only; update runs the identical staged planner commit runs."""
    from app.domain import spatial_store as ss
    tl = _get_timeline(session, project, payload)
    allowed = {
        "timeline.spatial.bind": _SPATIAL_BIND_FIELDS,
        "timeline.spatial.unbind": _SPATIAL_ENVELOPE,
        "timeline.spatial.update": _SPATIAL_ENVELOPE | {"operations"},
    }[command_type]
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    from app.domain import timeline as tld
    try:
        clip = tld.get_clip(session, tl, str(payload.get("clip_id") or ""))
    except KeyError:
        raise CommandError(
            404, "clip not found on this timeline") from None
    try:
        if command_type == "timeline.spatial.bind":
            row = ss._path_row(session, project.id,
                               str(payload.get("path_id") or ""))
            fields = {k: payload[k] for k in (
                "enabled", "mode", "direction", "orientation",
                "orientation_offset_deg", "time_domain",
                "static_progress") if k in payload}
            # Full contract validation — identical to the commit write.
            from app.domain import spatial as S
            state = dict(S.BINDING_DEFAULTS)
            state["path_id"] = row.id
            state.update(fields)
            try:
                S.validate_binding_state(state)
            except S.SpatialError as exc:
                raise ss.SpatialStoreError(str(exc))
            existing = ss._binding_row(session, clip.id)
            if existing is not None:
                raise ss.SpatialStoreError(
                    f"clip '{clip.id}' already has a spatial binding — "
                    "update or unbind it instead")
            return {"clip": clip, "path": row,
                    "effects": [{"op": "spatial.bind",
                                 "clip_id": clip.id, "path_id": row.id,
                                 "enabled": state["enabled"]}]}
        if command_type == "timeline.spatial.unbind":
            if ss._binding_row(session, clip.id) is None:
                raise ss.SpatialStoreError(
                    f"clip '{clip.id}' has no spatial binding")
            return {"clip": clip,
                    "effects": [{"op": "spatial.unbind",
                                 "clip_id": clip.id}]}
        ops = payload.get("operations")
        if not isinstance(ops, list) or not ops:
            raise CommandError(422, "operations must be a non-empty "
                                    "list")
        plan = ss.plan_binding_ops(session, tl, clip.id, ops)
        return {"clip": clip, "effects": plan["effects"],
                "state": plan["state"]}
    except ss.SpatialStoreError as exc:
        raise CommandError(422, str(exc)) from exc
    except KeyError as exc:
        raise CommandError(
            404, str(exc).strip("'")) from None


# AVEP-4-I5 — envelope fields the timeline.composite.* commands may
# carry. `set` is create-or-update; `matte` binds/replaces/clears;
# `ops` stages the bounded batch; `reset` removes the row.
_COMPOSITE_SET_FIELDS = frozenset(
    {"timeline_id", "expected_timeline", "clip_id",
     "enabled", "blend_mode", "locked"})
_COMPOSITE_MATTE_FIELDS = frozenset(
    {"timeline_id", "expected_timeline", "clip_id",
     "mode", "source_clip_id"})
_COMPOSITE_OPS_FIELDS = frozenset(
    {"timeline_id", "expected_timeline", "clip_id", "operations"})
_COMPOSITE_RESET_FIELDS = frozenset(
    {"timeline_id", "expected_timeline", "clip_id"})


def _plan_composite(session: Session, project: Project,
                    command_type: str, payload: dict) -> dict:
    """Validate payload shape + resolve the target clip/layer —
    read-only; commit runs the identical staged planner."""
    from app.domain import composite as COMP
    from app.domain import composite_store as cs
    tl = _get_timeline(session, project, payload)
    allowed = {
        "timeline.composite.set": _COMPOSITE_SET_FIELDS,
        "timeline.composite.matte": _COMPOSITE_MATTE_FIELDS,
        "timeline.composite.ops": _COMPOSITE_OPS_FIELDS,
        "timeline.composite.reset": _COMPOSITE_RESET_FIELDS,
    }[command_type]
    extra = set(payload) - allowed
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    from app.domain import timeline as tld
    try:
        clip = tld.get_clip(session, tl, str(payload.get("clip_id") or ""))
    except KeyError:
        raise CommandError(
            404, "clip not found on this timeline") from None
    try:
        if command_type == "timeline.composite.set":
            row = cs._layer_row(session, clip.id)
            if row is not None and row.locked and \
                    payload.get("locked") is not False:
                raise cs.CompositeStoreError(
                    f"clip '{clip.id}' layer is locked — unlock "
                    "before mutating composite properties")
            state = dict(COMP.LAYER_DEFAULTS)
            state["matte"] = dict(COMP.MATTE_DEFAULTS)
            if row is not None:
                state = cs.layer_contract(row)
            for k in ("enabled", "blend_mode", "locked"):
                if k in payload:
                    state[k] = payload[k]
            try:
                st = COMP.validate_layer_state(state)
            except COMP.CompositeError as exc:
                raise cs.CompositeStoreError(str(exc))
            return {"clip": clip,
                    "effects": [{"op": "composite.set",
                                 "clip_id": clip.id,
                                 "enabled": st["enabled"],
                                 "blend_mode": st["blend_mode"],
                                 "locked": st["locked"],
                                 "creates": row is None}]}
        if command_type == "timeline.composite.matte":
            row = cs._layer_row(session, clip.id)
            if row is None:
                raise cs.CompositeStoreError(
                    f"clip '{clip.id}' has no composite layer — "
                    "timeline.composite.set first")
            if row.locked:
                raise cs.CompositeStoreError(
                    f"clip '{clip.id}' layer is locked — unlock "
                    "before mutating composite properties")
            mode = payload.get("mode")
            if mode not in COMP.MATTE_MODES:
                raise cs.CompositeStoreError(
                    "mode must be one of "
                    + ", ".join(COMP.MATTE_MODES))
            m = dict(COMP.MATTE_DEFAULTS)
            m["mode"] = mode
            if mode != "none":
                sid = payload.get("source_clip_id")
                if not isinstance(sid, str) or not sid:
                    raise cs.CompositeStoreError(
                        "source_clip_id is required when mode != none")
                m["source_clip_id"] = sid
                cs._validate_matte_op(session, tl, clip.id, m)
                edges = cs._timeline_edges(
                    session, tl.id, exclude_clip=clip.id)
                edges[clip.id] = sid
                try:
                    COMP.check_matte_graph(edges)
                except COMP.CompositeError as exc:
                    raise cs.CompositeStoreError(str(exc))
            return {"clip": clip,
                    "effects": [{"op": "composite.matte",
                                 "clip_id": clip.id,
                                 "mode": mode,
                                 "source_clip_id":
                                     m.get("source_clip_id"),
                                 "before": dict(
                                     cs.layer_contract(row)["matte"])}]}
        if command_type == "timeline.composite.reset":
            if cs._layer_row(session, clip.id) is None:
                raise cs.CompositeStoreError(
                    f"clip '{clip.id}' has no composite layer")
            return {"clip": clip,
                    "effects": [{"op": "composite.reset",
                                 "clip_id": clip.id}]}
        ops = payload.get("operations")
        if not isinstance(ops, list) or not ops:
            raise CommandError(422, "operations must be a non-empty "
                                    "list")
        plan = cs.plan_layer_ops(session, tl, clip.id, ops)
        return {"clip": clip, "effects": plan["effects"],
                "state": plan["state"]}
    except cs.CompositeStoreError as exc:
        raise CommandError(422, str(exc)) from exc
    except KeyError as exc:
        raise CommandError(
            404, str(exc).strip("'")) from None


# AVEP-3-I3 — envelope fields the timeline.camera.* commands may carry.
_CAMERA_ASSIGN_ENVELOPE = frozenset(
    {"timeline_id", "expected_timeline", "shot_id", "camera_id"})


def _plan_camera_assign(session: Session, project: Project,
                        command_type: str, payload: dict) -> dict:
    """Validate payload shape + resolve the assignment scope/camera —
    read-only; the identical resolution commit performs."""
    from app.domain import camera_store as cs
    tl = _get_timeline(session, project, payload)
    extra = set(payload) - _CAMERA_ASSIGN_ENVELOPE
    if extra:
        raise CommandError(
            422, f"unknown payload field(s) on {command_type}: "
                 + ", ".join(sorted(extra)))
    shot_id = payload.get("shot_id")
    if shot_id is not None:
        shot_id = str(shot_id)
        shot = session.get(Shot, shot_id)
        if shot is None or shot.project_id != project.id:
            raise CommandError(404, "shot not found in this project")
    existing = cs._assignment_row(session, tl.id, shot_id)
    resolved = {"shot_id": shot_id,
                "existing_assignment": (
                    cs.assignment_state(existing)
                    if existing is not None else None)}
    if command_type == "timeline.camera.assign":
        try:
            cam = cs._camera_row(session, project.id,
                                 str(payload.get("camera_id") or ""))
        except KeyError:
            raise CommandError(
                404, "camera not found in this project") from None
        resolved.update(
            camera=cs.camera_state(cam),
            action=("replace" if existing is not None
                    and existing.camera_id != cam.id else "assign"))
        return {"tl": tl, "camera": cam, "shot_id": shot_id,
                "resolved": resolved,
                "effects": [{"op": "camera.assign",
                             "shot_id": shot_id,
                             "camera_id": cam.id,
                             "replaced": existing is not None}]}
    # timeline.camera.unassign
    if existing is None:
        raise CommandError(
            422, ("no camera assigned to this shot" if shot_id
                  else "no timeline fallback camera assigned"))
    resolved["action"] = "unassign"
    resolved["camera_id"] = existing.camera_id
    return {"tl": tl, "shot_id": shot_id, "resolved": resolved,
            "effects": [{"op": "camera.unassign",
                         "shot_id": shot_id,
                         "camera_id": existing.camera_id}]}


# ---- M2 validation helpers (project isolation is the invariant) ----

def _get_scene(session: Session, project: Project, payload: dict):
    from app.domain import storyboard as sb
    try:
        return sb.get_scene(session, payload.get("scene_id") or "", project.id)
    except KeyError:
        raise CommandError(404, "scene not found in this project") from None


def _get_shot(session: Session, project: Project, payload: dict):
    from app.domain import storyboard as sb
    try:
        return sb.get_shot(session, payload.get("shot_id") or "", project.id)
    except KeyError:
        raise CommandError(404, "shot not found in this project") from None


def _get_character(session: Session, project: Project, payload: dict):
    from app.domain import storyboard as sb
    try:
        return sb.get_character(session, payload.get("character_id") or "", project.id)
    except KeyError:
        raise CommandError(404, "character not found in this project") from None


def _get_keyframe(session: Session, project: Project, payload: dict):
    from app.domain import keyframes as kd
    try:
        return kd._get(session, project.id, payload.get("keyframe_id") or "")
    except ValueError:
        raise CommandError(404, "keyframe not found in this project") from None


def _validate_keyframe(session: Session, project: Project,
                       command_type: str, payload: dict) -> None:
    """A3 — keyframe command validation. Field-level checks run the
    same parse functions commit uses, so preview and commit can never
    disagree."""
    from app.domain import keyframes as kd

    def _fields() -> None:
        try:
            if "role" in payload and payload["role"] not in kd.KEYFRAME_ROLES:
                raise ValueError(
                    f"role must be one of {kd.KEYFRAME_ROLES}")
            if "frame" in payload:
                kd.parse_frame_position(payload.get("frame"))
            if "settings" in payload:
                kd.parse_settings(payload.get("settings"))
            if "continuity" in payload:
                kd.parse_continuity(session, project.id,
                                    payload.get("continuity"))
            for f in ("prompt", "negative_prompt"):
                if f in payload and len(payload.get(f) or "") > kd.PROMPT_MAX:
                    raise ValueError(f"{f} exceeds {kd.PROMPT_MAX} chars")
        except ValueError as exc:
            raise CommandError(422, str(exc)) from None

    if command_type == "keyframe.create":
        try:
            kd._active_shot(session, project.id, payload.get("shot_id") or "")
        except ValueError as exc:
            msg = str(exc)
            code = 404 if "not found" in msg else 422
            raise CommandError(code, msg) from None
        _fields()
        return
    k = _get_keyframe(session, project, payload)
    if command_type == "keyframe.update":
        _fields()
        return
    if command_type == "keyframe.revert":
        if not isinstance(payload.get("to_revision"), int) \
                or isinstance(payload.get("to_revision"), bool):
            raise CommandError(422, "to_revision must be an integer")
        return
    if command_type == "keyframe.generate":
        if k.status != "active":
            raise CommandError(422, "cannot generate from an archived keyframe")
        shot = session.get(Shot, k.shot_id)
        if shot is None or shot.status != "active":
            raise CommandError(422, "keyframe's shot is archived")
        if not ((payload.get("prompt") or kf_prompt(k) or "")).strip() \
                and not (shot.prompt or "").strip():
            raise CommandError(
                422, "keyframe has no prompt — write one or compose a draft")
        target = payload.get("execution_target") or "mock"
        if target not in ("mock", "local"):
            raise CommandError(
                422, "keyframe.generate execution_target must be 'mock' "
                     "or 'local' — real local inference must be "
                     "explicitly selected")
        if target == "local":
            # G2-A — same gates the compose applies at commit, checked
            # here so preview refuses honestly instead of approving a
            # request commit would reject.
            if payload.get("mock_hold"):
                raise CommandError(
                    422, "mock_hold applies only to the mock target — "
                         "the local adapter has no test barrier")
            local_adapter = payload.get("local_adapter") or "sdcpp-server"
            if local_adapter not in ("sdcpp-server", "sdcpp"):
                raise CommandError(
                    422, "local_adapter must be 'sdcpp-server' "
                         "(persistent worker) or 'sdcpp' (subprocess)")
            from app.db.models import Shot as _Shot
            _shot = session.get(_Shot, k.shot_id)
            settings = k.settings_json or {}
            model_key = (payload.get("model_key")
                         or settings.get("model_key"))
            _check_generation(session, project, {
                "prompt": payload.get("prompt") or kf_prompt(k),
                "model_key": model_key,
                "device": payload.get("device", "auto"),
                "shot_id": k.shot_id,
                "scene_id": _shot.scene_id if _shot else None,
            }, "gen.image.sdcpp-server" if local_adapter == "sdcpp-server"
               else "gen.image.sdcpp")
            if payload.get("loras"):
                # G2-B — run the full composer so preview applies every
                # commit gate (selection/binding/prompt-tag guard on the
                # composed prompt) instead of approving what commit
                # would refuse. The composer is a pure read.
                _compose_keyframe_generate(session, project, payload)
            return
        if payload.get("loras"):
            # Same refusal commit raises — loras never ride the mock
            # target and preview must not pretend otherwise.
            _compose_keyframe_generate(session, project, payload)
        parse_mock_hold(payload.get("mock_hold"))
        return
    if command_type == "keyframe.result":
        # Same freshness contract as commit — preview refuses what
        # commit would refuse (stale/superseded/archived).
        try:
            kd.check_result_fresh(session, k, payload)
        except ValueError as exc:
            raise CommandError(422, str(exc)) from None
        return
    if command_type == "keyframe.pin":
        if k.status != "active":
            raise CommandError(422, "keyframe is archived")
        if not k.result_asset_id:
            raise CommandError(422, "keyframe has no result asset to pin")
        return
    # archive / unarchive / result / compose: existence suffices —
    # status checks happen at commit.
    return


def kf_prompt(k) -> str:
    return k.prompt or ""


def _get_clip(session: Session, project: Project, payload: dict):
    from app.domain import motion_clips as mc
    try:
        return mc._get(session, project.id, payload.get("clip_id") or "")
    except ValueError:
        raise CommandError(404, "motion clip not found in this project") \
            from None


def _validate_clip(session: Session, project: Project,
                   command_type: str, payload: dict) -> None:
    """A4 — motion-clip validation. Field-level checks run the same
    parse functions commit uses, so preview and commit can never
    disagree."""
    from app.domain import motion_clips as mc

    def _fields() -> None:
        try:
            if "motion" in payload:
                mc.parse_motion(payload.get("motion"))
            if "camera" in payload:
                mc.parse_camera(session, project.id,
                                payload.get("camera"))
            if any(k in payload for k in ("duration_frames", "fps")):
                mc.parse_clip_timing({
                    "duration_frames": payload.get("duration_frames"),
                    "fps": payload.get("fps")})
            for f in ("prompt", "negative_prompt"):
                if f in payload \
                        and len(payload.get(f) or "") > mc.PROMPT_MAX:
                    raise ValueError(f"{f} exceeds {mc.PROMPT_MAX} chars")
        except ValueError as exc:
            raise CommandError(422, str(exc)) from None

    if command_type == "clip.create":
        try:
            mc._active_shot(session, project.id,
                            payload.get("shot_id") or "")
        except ValueError as exc:
            msg = str(exc)
            code = 404 if "not found" in msg else 422
            raise CommandError(code, msg) from None
        _fields()
        for kf_f in ("start_keyframe_id", "end_keyframe_id"):
            if payload.get(kf_f):
                try:
                    mc._kf(session, project.id, payload["shot_id"],
                           payload[kf_f], kf_f)
                except ValueError as exc:
                    raise CommandError(422, str(exc)) from None
        return
    c = _get_clip(session, project, payload)
    if command_type == "clip.update":
        _fields()
        return
    if command_type == "clip.revert":
        if not isinstance(payload.get("to_revision"), int) \
                or isinstance(payload.get("to_revision"), bool):
            raise CommandError(422, "to_revision must be an integer")
        return
    if command_type == "clip.generate":
        if c.status != "active":
            raise CommandError(422,
                               "cannot generate from an archived motion clip")
        shot = session.get(Shot, c.shot_id)
        if shot is None or shot.status != "active":
            raise CommandError(422, "motion clip's shot is archived")
        if not ((payload.get("prompt") or c.prompt or "")).strip() \
                and not (shot.prompt or "").strip():
            raise CommandError(
                422, "motion clip has no prompt — write one or compose a draft")
        parse_mock_hold(payload.get("mock_hold"))
        return
    if command_type == "clip.result":
        # Same freshness contract as commit — preview refuses what
        # commit would refuse (stale/superseded/archived).
        try:
            mc.check_result_fresh(session, c, payload)
        except ValueError as exc:
            raise CommandError(422, str(exc)) from None
        return
    # archive / unarchive / compose / revert: existence suffices —
    # status checks happen at commit.
    return


def _get_segment(session: Session, project: Project, payload: dict):
    from app.domain import dialogue as dlg
    try:
        return dlg._get(session, project.id,
                        payload.get("segment_id") or "")
    except ValueError:
        raise CommandError(404, "dialogue segment not found in this "
                               "project") from None


def _dialogue_lane(session: Session, project: Project, tl,
                   track_id: str | None):
    """Resolve the audio lane dialogue.place targets: an explicit
    track_id (must be kind=audio on this timeline) or the first audio
    lane. Refuses clearly — never silently lands on a video lane."""
    from app.domain import timeline as tld
    if track_id is not None:
        try:
            trk = tld.get_track(session, tl, track_id)
        except KeyError:
            raise CommandError(404, "track not found on this timeline") \
                from None
        if trk.kind != "audio":
            raise CommandError(
                422, f"track '{trk.name or trk.id}' is a {trk.kind} "
                     "lane — dialogue needs an audio lane")
        return trk
    trk = next((t for t in tld.list_tracks(session, tl.id)
                if t.kind == "audio"), None)
    if trk is None:
        raise CommandError(
            422, "timeline has no audio lane — add one before "
                 "placing dialogue")
    return trk


def _validate_dialogue(session: Session, project: Project,
                       command_type: str, payload: dict) -> None:
    """A5 — dialogue validation. Field-level checks run the same
    parse functions commit uses, so preview and commit can never
    disagree."""
    from app.domain import dialogue as dlg

    def _fields() -> None:
        try:
            if "text" in payload \
                    and len(payload.get("text") or "") > dlg.TEXT_MAX:
                raise ValueError(f"text exceeds {dlg.TEXT_MAX} chars")
            if "direction" in payload and len(
                    payload.get("direction") or "") > dlg.DIRECTION_MAX:
                raise ValueError(
                    f"direction exceeds {dlg.DIRECTION_MAX} chars")
            if "voice" in payload:
                dlg.parse_voice(payload.get("voice"))
            if "language" in payload:
                dlg.parse_language(payload.get("language"))
            if "pronunciation" in payload:
                dlg.parse_pronunciation(payload.get("pronunciation"))
            if "timing" in payload:
                dlg.parse_timing(session, project.id,
                                 payload.get("timing"))
        except ValueError as exc:
            raise CommandError(422, str(exc)) from None

    if command_type == "dialogue.create":
        _fields()
        try:
            dlg._validate_links(session, project.id, payload)
        except ValueError as exc:
            raise CommandError(422, str(exc)) from None
        return
    d = _get_segment(session, project, payload)
    if command_type == "dialogue.update":
        _fields()
        return
    if command_type == "dialogue.revert":
        if not isinstance(payload.get("to_revision"), int) \
                or isinstance(payload.get("to_revision"), bool):
            raise CommandError(422, "to_revision must be an integer")
        return
    if command_type == "dialogue.generate":
        if d.status != "active":
            raise CommandError(
                422, "cannot generate from an archived dialogue segment")
        if not ((payload.get("text") or d.text or "")).strip():
            raise CommandError(
                422, "dialogue segment has no text — write the line "
                     "first")
        parse_mock_hold(payload.get("mock_hold"))
        return
    if command_type == "dialogue.result":
        try:
            dlg.check_result_fresh(session, d, payload)
        except ValueError as exc:
            raise CommandError(422, str(exc)) from None
        return
    if command_type == "dialogue.place":
        if d.status != "active":
            raise CommandError(
                422, "cannot place an archived dialogue segment")
        if not d.result_asset_id:
            raise CommandError(
                422, "dialogue segment has no audio result — generate "
                     "first")
        try:
            tl = _get_timeline(session, project, payload)
        except CommandError:
            raise
        _dialogue_lane(session, project, tl,
                       payload.get("track_id"))
        if payload.get("start_frames") is not None:
            from app.domain import timeline as tld
            try:
                tld._check_int(payload["start_frames"], "start_frames",
                               0, 1 << 30)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from None
        return
    # archive / unarchive / revert: existence suffices — status
    # checks happen at commit.
    return


def _get_plan(session: Session, project: Project, payload: dict):
    from app.domain import assembly as asm
    plan_id = payload.get("plan_id")
    if not plan_id and payload.get("timeline_id"):
        tl = _get_timeline(session, project, payload)
        plan = asm.plan_for_timeline(session, project.id, tl.id)
        if plan is None:
            raise CommandError(
                404, "no assembly plan for this timeline — "
                     "run assembly.plan first")
        return plan
    if not isinstance(plan_id, str) or not plan_id:
        raise CommandError(422, "plan_id (or timeline_id) is required")
    try:
        return asm.get_plan(session, project.id, plan_id)
    except ValueError as exc:
        raise CommandError(404, str(exc)) from None


def _validate_assembly(session: Session, project: Project,
                       command_type: str, payload: dict) -> None:
    """A6 — field-level checks on the same paths commit uses."""
    from app.domain import assembly as asm
    if command_type == "assembly.plan":
        tl = _get_timeline(session, project, payload)
        name = payload.get("name")
        if name is not None and not isinstance(name, str):
            raise CommandError(422, "name must be a string")
        if name is not None and len(name) > asm.NAME_MAX:
            raise CommandError(422, f"name exceeds {asm.NAME_MAX} chars")
        return
    plan = _get_plan(session, project, payload)
    if command_type == "assembly.apply":
        rc = payload.get("resolve_conflicts") or "skip"
        if rc not in ("skip", "replace"):
            raise CommandError(
                422, "resolve_conflicts must be 'skip' or 'replace'")
        keys = payload.get("replace_keys")
        if keys is not None and not (
                isinstance(keys, list)
                and all(isinstance(k, str) for k in keys)):
            raise CommandError(422, "replace_keys must be a list of "
                                    "item keys")
        if rc == "replace" and not keys:
            raise CommandError(
                422, "resolve_conflicts='replace' requires "
                     "replace_keys naming the approved previewed "
                     "conflict items — broad replace is not allowed")
        if rc == "skip" and keys:
            raise CommandError(
                422, "replace_keys requires resolve_conflicts='replace'")
        if plan.status not in ("draft", "applied"):
            raise CommandError(
                422, f"plan status '{plan.status}' cannot be applied")
        return
    if command_type == "assembly.review":
        status = payload.get("status")
        if status not in asm.REVIEW_STATUSES:
            raise CommandError(
                422, f"status must be one of "
                     f"{', '.join(asm.REVIEW_STATUSES)}")
        if not any(payload.get(k) is not None for k in
                   ("item_ids", "scene_id", "shot_id")):
            raise CommandError(
                422, "a review target is required — item_ids, "
                     "scene_id, or shot_id")
        ids = payload.get("item_ids")
        if ids is not None and not (
                isinstance(ids, list)
                and all(isinstance(i, str) for i in ids)):
            raise CommandError(422, "item_ids must be a list of ids")
        note = payload.get("note")
        if note is not None and not isinstance(note, str):
            raise CommandError(422, "note must be a string")
        return
    if command_type == "assembly.revert":
        if not isinstance(payload.get("to_revision"), int) \
                or isinstance(payload.get("to_revision"), bool):
            raise CommandError(422, "to_revision must be an integer")
        return


def _get_screenplay(session: Session, project: Project, payload: dict):
    from app.domain import screenplay as spd
    try:
        return spd.get_screenplay(
            session, payload.get("screenplay_id") or "", project.id)
    except KeyError:
        raise CommandError(404, "screenplay not found in this project") from None


def _get_sp_scene(session: Session, project: Project, payload: dict):
    from app.domain import screenplay as spd
    try:
        return spd.get_sp_scene(
            session, payload.get("sp_scene_id") or "", project.id)
    except KeyError:
        raise CommandError(404, "screenplay scene not found in this project") from None


def _require_scene_cast(session: Session, project: Project, payload: dict) -> None:
    from app.db.models import SceneCharacter
    row = session.execute(
        select(SceneCharacter).where(
            SceneCharacter.scene_id == payload.get("scene_id"),
            SceneCharacter.character_id == payload.get("character_id"),
            SceneCharacter.project_id == project.id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise CommandError(404, "character is not in this scene's cast")


def _require_shot_cast(session: Session, project: Project, payload: dict) -> None:
    from app.db.models import ShotCharacter
    row = session.execute(
        select(ShotCharacter).where(
            ShotCharacter.shot_id == payload.get("shot_id"),
            ShotCharacter.character_id == payload.get("character_id"),
            ShotCharacter.project_id == project.id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise CommandError(404, "character is not in this shot's cast")


def _check_cast_state(session: Session, project: Project, payload: dict, *, partial: bool) -> None:
    """Validate cast.state: schema types, then project-scope on every
    reference_asset_id (rejects foreign + dead IDs before any write)."""
    from app.domain import cast_state
    try:
        st = cast_state.parse_shot_cast_state(payload.get("state"), partial=partial)
    except cast_state.CastStateError as e:
        raise CommandError(422, str(e)) from None
    for aid in st["reference_asset_ids"] or []:
        a = session.get(Asset, aid)
        if a is None or a.project_id != project.id:
            raise CommandError(404, "reference asset not found in this project")


def _check_generation(session: Session, project: Project, payload: dict,
                      adapter_id: str = "gen.image.sdcpp") -> None:
    """generate.image / .persistent: model must be known, licensed, declared
    compatible with the selected adapter, and actually installed; referenced
    shot/scene must belong to the project; device selection must be sane."""
    bad = EXECBIND_CLIENT_KEYS & payload.keys()
    if bad:
        raise CommandError(
            422, "internal execution-binding fields are not "
                 f"client-settable: {sorted(bad)}")
    from app.domain import model_catalog, model_files

    from app.db.models import Scene, Shot

    if not (payload.get("prompt") or "").strip():
        raise CommandError(422, "prompt is required for image generation")
    spec = model_catalog.get(payload.get("model_key") or "")
    if spec is None:
        raise CommandError(422, f"unknown model '{payload.get('model_key')}' — pick an installed model")
    if spec.modality != "image" or "text2image" not in spec.modes:
        raise CommandError(
            422, f"{spec.display_name} is a {spec.modality} model — generate.image requires a text2image model")
    if spec.support not in ("production", "tested"):
        raise CommandError(
            422, f"{spec.display_name} is {spec.support} — catalog-visible but not usable for generation yet")
    if not spec.license.get("commercial_ok", True):
        raise CommandError(422, f"{spec.display_name} has a restricted license and cannot generate")
    if not model_catalog.serves_adapter(spec, adapter_id):
        raise CommandError(
            422, f"{spec.display_name} is not declared compatible with adapter "
                 f"'{adapter_id}' — its request contract is unverified for that path")
    with session.no_autoflush:
        weight = model_files.installed_file(session, None, spec)
    if weight is None:
        raise CommandError(
            422, f"{spec.display_name} is not installed — install it from the Model Manager first")

    device = payload.get("device", "auto")
    if isinstance(device, str) and device not in ("auto", "cpu"):
        raise CommandError(422, f"invalid device '{device}' — use 'auto', 'cpu', or a GPU index")
    if isinstance(device, bool) or (isinstance(device, (int, float)) and int(device) < 0):
        raise CommandError(422, "invalid GPU index")

    shot_id = payload.get("shot_id")
    if shot_id:
        shot = session.get(Shot, shot_id)
        if shot is None or shot.project_id != project.id:
            raise CommandError(404, "shot not found in this project")
        if payload.get("scene_id") and shot.scene_id != payload["scene_id"]:
            raise CommandError(422, "shot does not belong to the given scene")
    if payload.get("scene_id") and session.get(Scene, payload["scene_id"]) is None:
        raise CommandError(404, "scene not found in this project")


# B-3c — B-1 LoRA gate extracted to app/domain/lora_resolve.py (shared
# with the read-only resolution preview). See that module.


def _experimental_ok() -> bool:
    """Dev/validation escape hatch: ATOMIC_ALLOW_EXPERIMENTAL_GEN=1 lets
    'experimental' catalog entries generate so a candidate can be validated
    end-to-end before its support tier is raised. Off by default; never a
    shipped default — the UI shows the honest tier regardless."""
    import os
    return os.environ.get("ATOMIC_ALLOW_EXPERIMENTAL_GEN") == "1"


def _check_video_generation(session: Session, project: Project, payload: dict) -> None:
    """generate.video: multi-component video model installed, prompt or a
    project image asset for i2v, sane frames/fps/device."""
    bad = EXECBIND_CLIENT_KEYS & payload.keys()
    if bad:
        raise CommandError(
            422, "internal execution-binding fields are not "
                 f"client-settable: {sorted(bad)}")
    from app.domain import model_catalog, model_files

    from app.db.models import Asset, Scene, Shot

    if payload.get("loras"):
        # G2-B — loras are image-adapter selections. A video request
        # carrying them fails closed rather than silently stripping them.
        raise CommandError(
            422, "loras are image-adapter selections only — video "
                 "generation refuses rather than dropping them")
    if not (payload.get("prompt") or "").strip() and not payload.get("image_asset_id"):
        raise CommandError(422, "a prompt or a source image is required for video generation")
    spec = model_catalog.get(payload.get("model_key") or "")
    if spec is None:
        raise CommandError(422, f"unknown model '{payload.get('model_key')}' — pick an installed model")
    if spec.modality != "video":
        raise CommandError(
            422, f"{spec.display_name} is a {spec.modality} model — generate.video requires a video model")
    if spec.support not in ("production", "tested") and not _experimental_ok():
        raise CommandError(
            422, f"{spec.display_name} is {spec.support} — catalog-visible but not usable for generation yet")
    if not spec.license.get("commercial_ok", True):
        raise CommandError(422, f"{spec.display_name} has a restricted license and cannot generate")
    with session.no_autoflush:
        weight = model_files.installed_file(session, None, spec)
        vae = model_files.installed_component(session, None, spec, "vae") if weight else None
        tenc = model_files.installed_component(session, None, spec, "text_encoder") if weight else None
    if weight is None:
        raise CommandError(
            422, f"{spec.display_name} is not installed — install it from the Model Manager first")
    if vae is None or tenc is None:
        raise CommandError(
            422, f"{spec.display_name} is missing components — reinstall it from the Model Manager")

    image_asset_id = payload.get("image_asset_id")
    if image_asset_id:
        if "image2video" not in spec.modes:
            raise CommandError(422, f"{spec.display_name} does not support image-to-video")
        a = session.get(Asset, image_asset_id)
        if a is None or a.project_id != project.id or a.kind != "image":
            raise CommandError(404, "source image not found in this project")
    elif spec.modes and "text2video" not in spec.modes:
        # i2v-only model — a prompt alone cannot run it.
        raise CommandError(
            422, f"{spec.display_name} has no text-to-video mode — "
                 "a source image is required")

    frames = int(payload.get("frames") or spec.capabilities.get("frames", {}).get("default", 33))
    fc = spec.capabilities.get("frames", {})
    if not fc.get("min", 1) <= frames <= fc.get("max", 129):
        raise CommandError(422, f"frames {frames} outside {fc.get('min', 1)}–{fc.get('max', 129)} for this model")

    # C4-D review — the rest of the declared contract is enforced, not
    # just frames: output dims must be a catalog preset (explicit — no
    # silent stretch/crop of the source), and fps/steps/cfg/sampler are
    # bounded by the catalog entry.
    caps = spec.capabilities
    w, h = payload.get("width"), payload.get("height")
    if (w is None) != (h is None):
        raise CommandError(422, "width and height must be given together")
    if w is not None:
        try:
            w, h = int(w), int(h)
        except (TypeError, ValueError):
            raise CommandError(422, "width/height must be integers")
        presets = (caps.get("sizes") or {}).get("presets") or []
        if presets:
            if not any(p.get("w") == w and p.get("h") == h
                       for p in presets):
                raise CommandError(
                    422, f"{w}×{h} is not a supported size for "
                         f"{spec.display_name} — presets: "
                         + ", ".join(f"{p.get('w')}×{p.get('h')}"
                                     for p in presets))
        elif not (64 <= w <= 2048 and 64 <= h <= 2048):
            raise CommandError(422, f"{w}×{h} outside 64–2048 bounds")
    fps_v = payload.get("fps")
    if fps_v is not None:
        try:
            fps_v = int(fps_v)
        except (TypeError, ValueError):
            raise CommandError(422, "fps must be an integer")
        fp = caps.get("fps", {})
        opts = fp.get("options")
        if opts and fps_v not in opts:
            raise CommandError(
                422, f"fps {fps_v} unsupported — options: {opts}")
        if not opts and not fp.get("min", 1) <= fps_v <= fp.get("max", 60):
            raise CommandError(
                422, f"fps {fps_v} outside "
                     f"{fp.get('min', 1)}–{fp.get('max', 60)}")
    steps_v = payload.get("steps")
    if steps_v is not None:
        try:
            steps_v = int(steps_v)
        except (TypeError, ValueError):
            raise CommandError(422, "steps must be an integer")
        sc = caps.get("steps", {})
        if not sc.get("min", 1) <= steps_v <= sc.get("max", 100):
            raise CommandError(
                422, f"steps {steps_v} outside "
                     f"{sc.get('min', 1)}–{sc.get('max', 100)}")
    cfg_v = payload.get("cfg")
    if cfg_v is not None:
        try:
            cfg_v = float(cfg_v)
        except (TypeError, ValueError):
            raise CommandError(422, "cfg must be a number")
        cc = caps.get("cfg", {})
        if not cc.get("min", 0.0) <= cfg_v <= cc.get("max", 30.0):
            raise CommandError(
                422, f"cfg {cfg_v} outside "
                     f"{cc.get('min', 0.0)}–{cc.get('max', 30.0)}")
    sampler = payload.get("sampler")
    if sampler is not None and caps.get("samplers") \
            and sampler not in caps["samplers"]:
        raise CommandError(
            422, f"sampler '{sampler}' unsupported — "
                 f"options: {caps['samplers']}")

    device = payload.get("device", "auto")
    if isinstance(device, str) and device not in ("auto", "cpu"):
        raise CommandError(422, f"invalid device '{device}' — use 'auto', 'cpu', or a GPU index")
    if isinstance(device, bool) or (isinstance(device, (int, float)) and int(device) < 0):
        raise CommandError(422, "invalid GPU index")

    shot_id = payload.get("shot_id")
    if shot_id:
        shot = session.get(Shot, shot_id)
        if shot is None or shot.project_id != project.id:
            raise CommandError(404, "shot not found in this project")
        if payload.get("scene_id") and shot.scene_id != payload["scene_id"]:
            raise CommandError(422, "shot does not belong to the given scene")
    if payload.get("scene_id") and session.get(Scene, payload["scene_id"]) is None:
        raise CommandError(404, "scene not found in this project")


def _check_storyboard_links(session: Session, project: Project, payload: dict) -> None:
    from app.db.models import Location, World
    for key, model, label in (
        ("world_id", World, "world"), ("location_id", Location, "location"),
    ):
        lid = payload.get(key)
        if lid is None:
            continue
        row = session.get(model, lid)
        if row is None or row.project_id != project.id:
            raise CommandError(404, f"{label} not found in this project")
    tid = payload.get("thumbnail_asset_id")
    if tid:
        a = session.get(Asset, tid)
        if a is None or a.project_id != project.id:
            raise CommandError(404, "thumbnail asset not found in this project")


def _check_shot_fields(payload: dict) -> None:
    from app.domain import storyboard as sb
    st = payload.get("shot_type")
    if st is not None and st not in sb.SHOT_TYPES:
        raise CommandError(422, f"unknown shot_type '{st}'")
    dur = payload.get("duration_sec")
    if dur is not None and float(dur) < 0:
        raise CommandError(422, "duration_sec cannot be negative")


def _check_shot_planning(session: Session, project: Project,
                         payload: dict) -> None:
    """A2 — validate the optional shot-planning document at preview so
    bad enums/refs fail before commit, not at write time."""
    if "planning" not in payload:
        return
    from app.domain import storyboard as sb
    try:
        sb.parse_shot_planning(session, project.id, payload["planning"])
    except ValueError as exc:
        raise CommandError(422, str(exc)) from None


def _diff_for(command_type: str, payload: dict) -> dict[str, Any]:
    """Small human-readable diff for previews."""
    return {"summary": _summary(command_type, payload)}


def _preview_cost_estimate(command_type: str, payload: dict) -> dict | None:
    """Structured authoritative estimate for the preview response.

    Recomputed through the same pure catalog functions _validate applied
    (pick model → estimate) so the returned figure IS the number the
    commit path validates against — the UI must render this value, and
    any client-side hint is preliminary only. None for commands without
    a catalog estimate or when the estimate is not computable."""
    if command_type not in ("generate.text.cloud", "generate.image.cloud",
                            "generate.image.img2img", "generate.image.edit"):
        return None
    from app.domain import bridge as _bridge
    from app.domain import cloud_cost as _cc
    provider = _bridge.get_provider(payload.get("provider_key"))
    if provider is None:
        return None
    prompt = (payload.get("prompt") or "").strip()
    if command_type == "generate.text.cloud":
        model = _cc.pick_text_model(provider, payload.get("model_id"))
        if model is None:
            return None
        est = _cc.estimate_text_cost(model, prompt)
    else:
        model = _cc.pick_image_model(provider, payload.get("model_id"))
        if model is None:
            return None
        est = _cc.estimate_image_cost(
            model, count=1, size=payload.get("size"),
            quality=payload.get("quality"), prompt=prompt)
    return {"est_cost_usd": est["est_cost_usd"],
            "unit": est.get("unit"), "currency": "USD",
            "is_estimate": True, "simulated": True,
            "settlement": "usage-based",
            "rates_checked": est.get("rates_checked")}


def _execbind_adapter(command_type: str) -> str:
    return JOB_COMMANDS[command_type]


def _execbind_effective_adapter(command_type: str, payload: dict,
                                adapter_id: str | None) -> str:
    """The adapter pinned execution would actually dispatch — the
    composed local-adapter stamp wins over the command default exactly
    as the job-enqueue path resolves it, so a trusted preview refuses
    the same routing a commit would (E1: enforcement binds the
    EFFECTIVE adapter, never the command name alone)."""
    if adapter_id is not None:
        return adapter_id
    if payload.get("execution_target") == "local" \
            and payload.get("local_adapter_id"):
        return payload["local_adapter_id"]
    return _execbind_adapter(command_type)


def _execbind_adapter_supported(adapter_id: str) -> bool:
    from app.domain import model_files
    return adapter_id in model_files.EXECBIND_SUPPORTED_ADAPTERS


def _execbind_refuse_persistent(adapter_id: str):
    """Stable controlled refusal (E1) — pinned execution is a
    subprocess-adapter contract; a persistent runtime cannot prove
    loaded-model identity at the execution boundary."""
    raise CommandError(
        422, {"error": "execbind:persistent_runtime_unsupported",
              "detail": f"pinned execution is supported on the standard "
                        f"subprocess adapters only — '{adapter_id}' is "
                        f"a persistent runtime whose loaded-model "
                        f"identity cannot be established at the "
                        f"execution boundary"})


def _execbind_roles(spec, command_type: str,
                    payload: dict) -> tuple[str, ...]:
    from app.domain import model_files
    return model_files.execbind_roles(
        spec, adapter_id=_execbind_adapter(command_type),
        has_image_input=bool(payload.get("image_asset_id")))


def _execbind_commit(session: Session, command_type: str, payload: dict,
                     expected: dict | None,
                     adapter_id: str | None = None) -> dict:
    """Trusted-internal execbind resolution at commit (U-5d-0).

    Without an expected binding: build one server-side now — exactly
    one eligible installation or refusal (D3). With `expected` (the
    binding produced by a trusted validation step): re-validate it
    against current records by the pinned install_id — a replacement
    installation under the same model_key never substitutes (P2).
    Raises CommandError on any refusal."""
    from app.domain import model_catalog, model_files
    spec = model_catalog.get(payload.get("model_key") or "")
    if spec is None:
        raise CommandError(422, "unknown model "
                                f"'{payload.get('model_key')}'")
    adapter_id = _execbind_effective_adapter(
        command_type, payload, adapter_id)
    if not _execbind_adapter_supported(adapter_id):
        _execbind_refuse_persistent(adapter_id)
    roles = _execbind_roles(spec, command_type, payload)
    try:
        if expected is None:
            install = model_files.resolve_install(session, spec.key)
            return model_files.build_execbind(
                session, spec, install, adapter_id=adapter_id,
                roles=roles, artifact_id=f"catalog:{spec.key}")
        return model_files.validate_execbind(
            session, spec, expected, adapter_id=adapter_id, roles=roles)
    except model_files.ExecbindError as exc:
        raise CommandError(
            422, {"error": exc.code, "detail": str(exc)}) from exc


def preview(session: Session, project: Project, *, command_type: str, payload: dict,
            scope: str, origin: str, target_type: str | None, target_id: str | None,
            vault=None, gpu_scheduler=None, adapter_registry=None,
            internal_execbind: bool = False) -> dict:
    if command_type not in SUPPORTED_COMMANDS:
        raise CommandError(422, f"unsupported command_type '{command_type}'")
    warnings = _validate(session, project, command_type, payload)
    # C4-B — shot.generate composes an inner image command; estimate and
    # resolved-reference surfacing run on the COMPOSED payload so the
    # approval reflects exactly what commit will build.
    eff, est_type = payload, command_type
    _sh = None
    if command_type == "shot.generate":
        try:
            _sh, est_type, eff = _compose_shot_generate(
                session, project, payload)
        except CommandError:
            est_type, eff = command_type, payload
    elif command_type == "shot.video":
        # C4-D — compose for the cost/vram estimate + resolved_shot pin.
        try:
            _sh, est_type, eff = _compose_shot_video(
                session, project, payload)
        except CommandError:
            est_type, eff = command_type, payload
    out = {
        "command": {
            "project_id": project.id,
            "command_type": command_type,
            "scope": scope,
            "origin": origin,
            "target_type": target_type,
            "target_id": target_id,
            "payload": payload,
        },
        "summary": _summary(command_type, payload),
        "affected": [{"type": "project", "id": project.id, "change": _summary(command_type, payload)}],
        "warnings": warnings,
        "diff": _diff_for(command_type, payload),
        "estimated_cost": {"compute": "local", "currency_usd": 0.0, "requires_approval": False},
        "cost_estimate": _preview_cost_estimate(est_type, eff),
        "current_revision": project.revision,
        "launches_generation": command_type in GENERATION_COMMANDS,
    }
    # C4-A — surface the resolved set contents so a UI approval can
    # fingerprint the ACTUAL assets+weights, not merely the set id; a
    # later set edit then changes the fingerprint. Commit re-resolves
    # and refuses a mismatch against expected_references.
    if eff.get("reference_set_id"):
        try:
            _rs, _entries, _ws = _refset_refs(session, project, eff)
            out["resolved_references"] = _entries
            # Seed + revision ride alongside: a pinned-seed or metadata
            # edit changes neither the member list nor the fingerprint,
            # so the approval pins the set identity itself.
            out["resolved_set"] = {"id": _rs.id, "seed": _rs.seed,
                                   "revision": _rs.revision}
        except KeyError:
            pass  # _validate already reported the missing set
    if (command_type in ("shot.generate", "shot.video")
            and _sh is not None):
        # C4-B/D — the approval also pins the SHOT's generation-relevant
        # state (prompt, source, cast, continuity); set fingerprints
        # alone can't see those edits.
        out["resolved_shot"] = _shot_gen_fingerprint(session, _sh, eff)
    if eff.get("prompt_context"):
        # C5-C — the approval sees the COMPOSED prompt (user text +
        # context sections + omissions/conflicts) and pins its hash via
        # expected_prompt at commit.
        pc = eff["prompt_context"]
        out["resolved_prompt"] = {
            "prompt_sha256": pc["prompt_sha256"],
            "prompt": eff["prompt"],
            "user_prompt": eff.get("user_prompt"),
            "context_text": pc["context_text"],
            "sections": pc["sections"],
            "omitted": pc["omitted"],
            "conflicts": pc["conflicts"],
            "warnings": pc["warnings"],
            "budget": pc["budget"],
            "user_over_budget": pc["user_over_budget"],
        }
        out["warnings"] = out["warnings"] + pc["warnings"]
    if command_type == "shot.video" and _sh is not None:
        # C4-D — the approval pins the resolved generation parameters
        # (model, dims, duration, sampling) via expected_params at
        # commit; shot state is pinned separately by expected_shot.
        out["resolved_params"] = _shot_video_params(eff)
    if internal_execbind and command_type in EXECBIND_COMMANDS:
        # U-5d-0 — trusted-internal preview surfaces the binding commit
        # would validate: the caller pins it via execbind_expected so
        # the approved installation cannot drift before commit (P2).
        out["execution_binding"] = _execbind_commit(
            session, command_type, eff, expected=None)
    if (command_type.startswith("timeline.")
            and command_type != "timeline.create"
            and payload.get("timeline_id")):
        # C5-A — pin the timeline's revision so a clip op committed
        # after another timeline mutation refuses rather than applying
        # on a stale edit view.
        try:
            from app.domain import timeline as tld
            tl = _get_timeline(session, project, payload)
            out["resolved_timeline"] = {
                "id": tl.id, "revision": tl.revision,
                "clip_count": len(tld.list_clips(session, tl.id))}
            if command_type == "timeline.export":
                # C5-B — pin the exact EDL bytes this preview saw so a
                # commit after any timeline edit refuses.
                try:
                    out["resolved_timeline"]["edl_sha256"] = _edl_sha(
                        session, tl)
                except tld.TimelineError as exc:
                    # N1-A — honest unsupported-layout refusal at
                    # preview, not a misleading pin or a 500.
                    out["warnings"].append(str(exc))
            elif command_type == "timeline.preview.render":
                # P-4 — same discipline against the canonical v2
                # render doc's sha (the document the I5 engine pins).
                try:
                    from app.domain import preview as pvd
                    out["resolved_timeline"]["edl_sha256"] = \
                        pvd.edl_sha(session, tl)
                except tld.TimelineError as exc:
                    out["warnings"].append(str(exc))
        except CommandError:
            pass
    if command_type in ANIM_COMMAND_TYPES:
        # I3 — the approval sees the staged operation effects:
        # resolved channel/keyframe targets, resolved stored frames,
        # collision disposition and destructive flags — computed by the
        # identical planner commit runs; nothing here mutates.
        try:
            plan = _plan_anim(session, project, command_type, payload)
            out["resolved_anim"] = {
                "operations": plan["effects"],
                "clips": sorted(plan["clips"])}
            out["affected"] = out["affected"] + [
                {"type": "clip", "id": cid,
                 "change": "animation edit"} for cid in sorted(plan["clips"])]
        except CommandError:
            pass
    if command_type in TIMELINE_SPATIAL_COMMANDS:
        # AVEP-3-I1 — the approval sees the staged binding effects
        # computed by the identical planner commit runs; nothing here
        # mutates.
        try:
            plan = _plan_spatial(session, project, command_type, payload)
            out["resolved_spatial"] = {"operations": plan["effects"]}
            out["affected"] = out["affected"] + [
                {"type": "clip", "id": plan["clip"].id,
                 "change": "spatial binding edit"}]
        except CommandError:
            pass
    if command_type in TIMELINE_COMPOSITE_COMMANDS:
        # AVEP-4-I5 — the approval sees the staged layer effects
        # computed by the identical planner commit runs; nothing here
        # mutates.
        try:
            plan = _plan_composite(session, project, command_type,
                                   payload)
            out["resolved_composite"] = {"operations": plan["effects"]}
            out["affected"] = out["affected"] + [
                {"type": "clip", "id": plan["clip"].id,
                 "change": "composite layer edit"}]
        except CommandError:
            pass
    if command_type in TIMELINE_CAMERA_COMMANDS:
        # AVEP-3-I3 — the approval sees the resolved assignment scope +
        # the camera document an assign would activate (including a
        # declared replacement), computed by the identical resolution
        # commit runs; nothing here mutates.
        try:
            plan = _plan_camera_assign(session, project, command_type,
                                       payload)
            out["resolved_camera_assignment"] = plan["resolved"]
            if plan["resolved"].get("shot_id"):
                out["affected"] = out["affected"] + [
                    {"type": "shot", "id": plan["resolved"]["shot_id"],
                     "change": "camera assignment"}]
            else:
                out["affected"] = out["affected"] + [
                    {"type": "timeline",
                     "id": payload.get("timeline_id"),
                     "change": "camera fallback"}]
        except CommandError:
            pass
    if command_type.startswith("camera."):
        # AVEP-3-I3 — the approval pins the resolved camera document
        # (revision + spec) so a commit on a stale library view
        # refuses; camera.ops previews the staged op effects.
        try:
            _row = _resolve_camera_row(session, project, payload)
            out["resolved_camera"] = _camera_resolved_state(
                session, _row, command_type, payload)
        except CommandError:
            pass
    if command_type.startswith("camerafollow."):
        # AVEP-3-I4 — the approval pins the resolved follow document
        # (revision + spec) so a commit on a stale library view
        # refuses; camerafollow.ops previews the staged op effects.
        try:
            _frow = _resolve_follow_row(session, project, payload)
            out["resolved_camerafollow"] = _follow_resolved_state(
                session, _frow, command_type, payload)
        except CommandError:
            pass
    if command_type.startswith("trackcamera."):
        # AVEP-4-I3 — the approval pins the resolved binding document
        # (revision + spec) so a commit on a stale library view
        # refuses; trackcamera.ops previews the staged op effects.
        try:
            out["resolved_trackcamera"] = _trackcamera_resolved_state(
                session, project, command_type, payload)
        except CommandError:
            pass
    if command_type.startswith("track."):
        # AVEP-4-I1 — the approval pins the resolved track document
        # (revision + contract state) so a commit on a stale library
        # view refuses; track.ops previews the staged op effects;
        # track.run/retrack surface the same admission state the job
        # binds.
        try:
            out["resolved_track"] = _track_resolved_state(
                session, project, command_type, payload)
        except CommandError:
            pass
    if command_type.startswith("mask."):
        # AVEP-4-I2 — the approval pins the resolved mask document
        # (revision + contract state) so a commit on a stale view
        # refuses; mask.ops previews the staged op effects.
        try:
            out["resolved_mask"] = _mask_resolved_state(
                session, project, command_type, payload)
        except CommandError:
            pass
    if command_type.startswith("keyframe.") \
            and command_type != "keyframe.create":
        # A3 — the approval pins keyframe state (revision + gen-relevant
        # fields) via expected_keyframe at commit.
        try:
            _kf = _get_keyframe(session, project, payload)
            out["resolved_keyframe"] = _keyframe_fingerprint(_kf)
        except CommandError:
            pass
    if command_type == "keyframe.compose":
        # A3.2 — the proposal IS the preview: composed prompt + source
        # sections + warnings, before anything is written.
        try:
            _kf = _get_keyframe(session, project, payload)
            from app.domain import keyframes as _kd
            draft = _kd.compose_draft(session, project, _kf.id)
            out["resolved_draft"] = {
                "prompt": draft["prompt"],
                "prompt_sha256": draft["prompt_sha256"],
                "user_prompt": draft["user_prompt"],
                "context_text": draft["context_text"],
                "sections": draft["sections"],
                "omitted": draft["omitted"],
                "conflicts": draft["conflicts"],
                "warnings": draft["warnings"],
                "budget": draft["budget"],
            }
            out["warnings"] = out["warnings"] + draft["warnings"]
        except CommandError:
            pass
    if command_type == "keyframe.generate":
        # A3 — the approval sees the composed prompt it pins via
        # expected_prompt, plus the keyframe state pin.
        try:
            _kf, _req = _compose_keyframe_generate(
                session, project, payload)
            comp = _req["keyframe_generate"]["prompt_context"]
            if comp is not None:
                out["resolved_prompt"] = {
                    "prompt_sha256": comp["prompt_sha256"],
                    "prompt": _req["prompt"],
                    "user_prompt": _req["keyframe_generate"]["user_prompt"],
                    "context_text": comp["context_text"],
                    "sections": comp["sections"],
                    "omitted": comp["omitted"],
                    "conflicts": comp["conflicts"],
                    "warnings": comp["warnings"],
                    "budget": comp["budget"],
                    "user_over_budget": comp["user_over_budget"],
                }
                out["warnings"] = out["warnings"] + comp["warnings"]
        except CommandError:
            pass
    if command_type.startswith("clip.") \
            and command_type != "clip.create":
        # A4 — the approval pins clip state (revision + gen-relevant
        # fields) via expected_clip at commit.
        try:
            _c = _get_clip(session, project, payload)
            out["resolved_clip"] = _clip_fingerprint(_c)
        except CommandError:
            pass
    if command_type == "clip.compose":
        # A4.2 — the proposal IS the preview, before anything is written.
        try:
            _c = _get_clip(session, project, payload)
            from app.domain import motion_clips as _mc
            draft = _mc.compose_draft(session, project, _c.id)
            out["resolved_draft"] = {
                "prompt": draft["prompt"],
                "prompt_sha256": draft["prompt_sha256"],
                "user_prompt": draft["user_prompt"],
                "context_text": draft["context_text"],
                "sections": draft["sections"],
                "omitted": draft["omitted"],
                "conflicts": draft["conflicts"],
                "warnings": draft["warnings"],
                "budget": draft["budget"],
            }
            out["warnings"] = out["warnings"] + draft["warnings"]
        except CommandError:
            pass
    if command_type == "clip.generate":
        # A4 — the approval sees the composed prompt it pins via
        # expected_prompt, plus the clip state pin.
        try:
            _c, _req = _compose_clip_generate(
                session, project, payload)
            comp = _req["clip_generate"]["prompt_context"]
            if comp is not None:
                out["resolved_prompt"] = {
                    "prompt_sha256": comp["prompt_sha256"],
                    "prompt": _req["prompt"],
                    "user_prompt": _req["clip_generate"]["user_prompt"],
                    "context_text": comp["context_text"],
                    "sections": comp["sections"],
                    "omitted": comp["omitted"],
                    "conflicts": comp["conflicts"],
                    "warnings": comp["warnings"],
                    "budget": comp["budget"],
                    "user_over_budget": comp["user_over_budget"],
                }
                out["warnings"] = out["warnings"] + comp["warnings"]
        except CommandError:
            pass
    if command_type.startswith("dialogue.") \
            and command_type != "dialogue.create":
        # A5 — the approval pins segment state (revision + gen-relevant
        # fields) via expected_dialogue at commit.
        try:
            _d = _get_segment(session, project, payload)
            out["resolved_dialogue"] = _dialogue_fingerprint(_d)
        except CommandError:
            pass
    if command_type == "dialogue.generate":
        # A5 — the approval sees the exact audio plan it commits to:
        # the resolved voice + the deterministic duration estimate the
        # mock will produce.
        try:
            from app.domain import dialogue as _dlg
            _d = _get_segment(session, project, payload)
            _req = _compose_dialogue_generate(session, project, payload)
            out["resolved_audio"] = {
                "text": _req["text"],
                "text_sha256": _req["dialogue_generate"]["text_sha256"],
                "duration_s": _req["duration_s"],
                "sample_rate": _req["sample_rate"],
                "voice": _req["voice"],
                "simulated": True}
        except CommandError:
            pass
    if command_type == "dialogue.place":
        # A5 — the approval pins the resolved audio lane + source asset.
        try:
            _d = _get_segment(session, project, payload)
            tl = _get_timeline(session, project, payload)
            trk = _dialogue_lane(session, project, tl,
                                 payload.get("track_id"))
            out["resolved_audio_lane"] = {
                "timeline_id": tl.id, "track_id": trk.id,
                "track_name": trk.name,
                "result_asset_id": _d.result_asset_id}
        except CommandError:
            pass
    if command_type == "assembly.plan":
        # A6 — the approval sees the exact deterministic proposal:
        # ordered items, lane resolution, missing media, conflicts.
        try:
            from app.domain import assembly as _asm
            tl = _get_timeline(session, project, payload)
            plan = _asm.plan_for_timeline(session, project.id, tl.id)
            out["resolved_assembly"] = _asm.compute_plan(
                session, project.id, tl, plan=plan)
            c = out["resolved_assembly"]["counts"]
            out["summary"] = (
                f"{out['summary']} — {c['items']} items, "
                f"{c['missing']} missing, {c['conflicts']} conflicts")
            if c["conflicts"]:
                out["warnings"].append(
                    f"{c['conflicts']} item(s) conflict with manual "
                    "timeline edits — preserved unless replace is approved")
            if c["missing"]:
                out["warnings"].append(
                    f"{c['missing']} item(s) have missing media — "
                    "skipped at apply")
        except CommandError:
            pass
    if command_type == "assembly.apply":
        # A6 — the approval sees the apply decision walk before commit.
        try:
            from app.domain import assembly as _asm
            plan = _get_plan(session, project, payload)
            out["resolved_assembly"] = _asm.preview_apply(
                session, plan,
                resolve_conflicts=payload.get("resolve_conflicts")
                or "skip",
                replace_keys=payload.get("replace_keys"))
            if out["resolved_assembly"]["sources_stale"]:
                out["warnings"].append(
                    "sources changed since this plan was computed — "
                    "commit will refuse; re-run assembly.plan")
        except CommandError:
            pass
    if command_type in ("shotlist.scaffold", "shotlist.sync"):
        # A1 — the approval shows the full deterministic diff: proposed
        # adds, updates, archive-only removals, manual-edit conflicts
        # (which require per-shot approve ids at commit) and unchanged.
        try:
            sp = _get_screenplay(session, project, payload)
            out["shotlist_diff"] = spd.shotlist_plan(
                session, project.id, sp.id)
            c = out["shotlist_diff"]["counts"]
            out["summary"] = (
                f"{out['summary']} — {c['add']} new, {c['update']} updates, "
                f"{c['remove']} removals, {c['manual_edit']} manual-edit "
                f"conflicts, {c['unchanged']} unchanged")
            if c["manual_edit"]:
                out["warnings"].append(
                    f"{c['manual_edit']} shot(s) have manual edits that a "
                    "sync would overwrite — they apply only when listed "
                    "in approve_overwrite")
            if c["remove"]:
                out["warnings"].append(
                    f"{c['remove']} shot(s) no longer match screenplay "
                    "content — they are archived (never deleted) only "
                    "when listed in approve_remove")
        except CommandError:
            pass
    if command_type == "cloud.plan":
        # A7 — provider-neutral planning preview: capability + model
        # compatibility + cost estimate + budget headroom + credential
        # presence + availability, with the fingerprint a submit pins.
        from app.domain import cloudplan as _cp
        out["resolved_cloud"] = _cp.resolved_plan(
            session, project,
            provider_key=payload["provider_key"],
            task=payload["task"],
            model_id=payload.get("model_id"),
            est_cost_usd=payload.get("est_cost_usd"),
            max_cost_usd=payload.get("max_cost_usd"),
            vault=vault, registry=adapter_registry,
            adapter_for_command=lambda ct: _cloud_route_adapter(
                adapter_registry, ct, payload.get("provider_key")))
        if not out["resolved_cloud"].get("would_admit"):
            out["warnings"].append(
                out["resolved_cloud"].get("unavailable_reason")
                or "this plan would not be admitted as-is")
    if command_type == "sim.gpu.work" and gpu_scheduler is not None:
        # A7 — what the scheduler would do with this job RIGHT NOW:
        # the device it would land on (or the queue reason), without
        # taking the reservation. Dry-run via a scratch scheduler so
        # the preview never perturbs real state.
        from app.domain.gpu_sched import GpuScheduler
        sim = GpuScheduler(hw_probe=gpu_scheduler._probe,
                           prefs=gpu_scheduler._prefs())
        req = payload.get("requires") or []
        if isinstance(req, str):
            req = [req]
        idx = sim.acquire("__preview__", dict(payload),
                          est_vram=payload.get("est_vram_bytes"),
                          requires=req)
        out["resolved_gpu"] = {
            "would_schedule": idx is not None,
            "device": ("cpu" if idx == -1 else idx),
            "queue_reason": (None if idx is not None
                             else (sim.last_reason or "no free device")),
            "slots": gpu_scheduler.slots(),
            "lost_devices": gpu_scheduler.lost_devices(),
        }
    return out


# ---------- commit helpers ----------

def _commit_entity(session: Session, project: Project, command: CreativeCommand,
                   etype: str, op: str, payload: dict, audit: dict) -> None:
    if op == "create":
        e = bibles.create_entity(
            session, project.id, etype,
            name=payload["name"], summary=payload.get("summary", ""),
            data=payload.get("data") or payload.get("fields"),
            world_id=payload.get("world_id"), command_id=command.id,
        )
        audit["after"][f"{etype}_id"] = e.id
        return
    try:
        e = bibles.get_entity(session, etype, payload.get(f"{etype}_id") or "", project.id)
    except KeyError:
        raise CommandError(404, f"{etype} not found in this project") from None
    if op == "update":
        before = bibles.update_entity(
            session, e,
            name=payload.get("name"), summary=payload.get("summary"),
            data=payload.get("data") or payload.get("fields"),
            world_id=payload.get("world_id", ...),
            command_id=command.id,
            change_summary=payload.get("change_summary") or _summary("x.update", payload),
        )
        audit["before"][f"{etype}_id"] = e.id
        audit["before"]["snapshot"] = before
        audit["after"][f"{etype}_id"] = e.id
    elif op in ("archive", "unarchive"):
        before_status = bibles.archive_entity(
            session, e, archived=(op == "archive"), command_id=command.id
        )
        audit["before"]["status"] = before_status
        audit["after"]["status"] = e.status
        audit["after"][f"{etype}_id"] = e.id
    elif op == "revert":
        try:
            bibles.revert_entity(
                session, e, to_revision=int(payload["to_revision"]), command_id=command.id
            )
        except KeyError:
            raise CommandError(404, "revision not found") from None
        audit["after"][f"{etype}_id"] = e.id
        audit["after"]["reverted_to"] = int(payload["to_revision"])


def _duplicate_project(session: Session, project: Project, new_name: str, command: CreativeCommand) -> Project:
    """Copy all project-owned rows to a new project id. Asset blobs are NOT
    copied — new asset rows/versions reference the same immutable CAS
    files, so duplication is O(rows) regardless of media size."""
    from app.db.models import Character, Location, PromptDraft as PD, World

    clone = Project(
        id=new_id(), name=new_name, status="active", template=project.template,
        kind=project.kind, aspect_ratio=project.aspect_ratio, width=project.width,
        height=project.height, fps_num=project.fps_num, fps_den=project.fps_den,
        style=project.style, storage_location_id=project.storage_location_id,
        settings_json={**(project.settings_json or {}), "duplicated_from": project.id},
        revision=1,
    )
    session.add(clone)
    session.flush()

    draft = session.execute(select(PD).where(PD.project_id == project.id)).scalar_one_or_none()
    if draft is not None:
        session.add(PD(id=new_id(), project_id=clone.id, text=draft.text, scope=draft.scope))

    world_map: dict[str, str] = {}
    for w in session.execute(select(World).where(World.project_id == project.id)).scalars():
        nw = World(
            id=new_id(), project_id=clone.id, name=w.name, summary=w.summary,
            lore_json=dict(w.lore_json or {}), status=w.status, revision=w.revision,
        )
        session.add(nw)
        world_map[w.id] = nw.id
    char_map: dict[str, str] = {}
    for c in session.execute(select(Character).where(Character.project_id == project.id)).scalars():
        nc = Character(
            id=new_id(), project_id=clone.id, name=c.name, summary=c.summary,
            profile_json=dict(c.profile_json or {}), status=c.status, revision=c.revision,
        )
        session.add(nc)
        char_map[c.id] = nc.id
    loc_map: dict[str, str] = {}
    for loc in session.execute(select(Location).where(Location.project_id == project.id)).scalars():
        nl = Location(
            id=new_id(), project_id=clone.id,
            world_id=world_map.get(loc.world_id or "", None),
            name=loc.name, summary=loc.summary,
            details_json=dict(loc.details_json or {}), status=loc.status, revision=loc.revision,
        )
        session.add(nl)
        loc_map[loc.id] = nl.id
    asset_map: dict[str, str] = {}
    version_map: dict[str, str] = {}
    for a in session.execute(
        select(Asset).where(Asset.project_id == project.id, Asset.status != "deleted")
    ).scalars():
        na = Asset(
            id=new_id(), project_id=clone.id, name=a.name, kind=a.kind, origin=a.origin,
            scope=a.scope, status=a.status, uri=a.uri, sha256=a.sha256,
            byte_size=a.byte_size, provenance_json={**(a.provenance_json or {}), "duplicated_from": a.id},
        )
        session.add(na)
        session.flush()
        asset_map[a.id] = na.id
        # Re-point each version at the same immutable blob.
        for v in session.execute(
            select(AssetVersion).where(AssetVersion.asset_id == a.id).order_by(AssetVersion.version_no)
        ).scalars():
            nv = AssetVersion(
                id=new_id(), asset_id=na.id, version_no=v.version_no, sha256=v.sha256,
                media_json=dict(v.media_json or {}), command_id=command.id,
            )
            session.add(nv)
            session.flush()
            version_map[v.id] = nv.id
            if a.current_version_id == v.id:
                na.current_version_id = nv.id

    # M2 storyboard graph — scenes → scene cast → shots → shot cast,
    # then entity↔asset links. All references remap through the maps above.
    from app.db.models import EntityAssetLink, Scene, SceneCharacter, Shot, ShotCharacter

    scene_map: dict[str, str] = {}
    for s in session.execute(select(Scene).where(Scene.project_id == project.id)).scalars():
        ns = Scene(
            id=new_id(), project_id=clone.id, title=s.title, description=s.description,
            intent=s.intent, position=s.position, status=s.status,
            world_id=world_map.get(s.world_id or "", None),
            location_id=loc_map.get(s.location_id or "", None),
            continuity_json=dict(s.continuity_json or {}), revision=s.revision,
        )
        session.add(ns)
        session.flush()
        scene_map[s.id] = ns.id
    for scc in session.execute(
        select(SceneCharacter).where(SceneCharacter.project_id == project.id)
    ).scalars():
        if scc.scene_id not in scene_map or scc.character_id not in char_map:
            continue
        session.add(SceneCharacter(
            id=new_id(), project_id=clone.id, scene_id=scene_map[scc.scene_id],
            character_id=char_map[scc.character_id], position=scc.position,
            role=scc.role, notes_json=dict(scc.notes_json or {}),
        ))
    shot_map: dict[str, str] = {}
    for sh in session.execute(select(Shot).where(Shot.project_id == project.id)).scalars():
        if sh.scene_id not in scene_map:
            continue
        nsh = Shot(
            id=new_id(), project_id=clone.id, scene_id=scene_map[sh.scene_id],
            title=sh.title, description=sh.description, intent=sh.intent,
            prompt=sh.prompt, shot_type=sh.shot_type, duration_sec=sh.duration_sec,
            position=sh.position, status=sh.status,
            location_id=loc_map.get(sh.location_id or "", None),
            thumbnail_asset_id=asset_map.get(sh.thumbnail_asset_id or "", None),
            continuity_json=dict(sh.continuity_json or {}), revision=sh.revision,
        )
        session.add(nsh)
        session.flush()
        shot_map[sh.id] = nsh.id
    for shc in session.execute(
        select(ShotCharacter).where(ShotCharacter.project_id == project.id)
    ).scalars():
        if shc.shot_id not in shot_map or shc.character_id not in char_map:
            continue
        session.add(ShotCharacter(
            id=new_id(), project_id=clone.id, shot_id=shot_map[shc.shot_id],
            character_id=char_map[shc.character_id], position=shc.position,
            wardrobe_variant=shc.wardrobe_variant, blocking=shc.blocking,
            expression=shc.expression, emotion=shc.emotion,
            action_instructions=shc.action_instructions, dialogue=shc.dialogue,
            voice_override=shc.voice_override, model_ref=shc.model_ref,
            lora_json=list(shc.lora_json or []), continuity_json=dict(shc.continuity_json or {}),
        ))
    entity_id_map = {**char_map, **world_map, **loc_map}
    for link in session.execute(
        select(EntityAssetLink).where(EntityAssetLink.project_id == project.id)
    ).scalars():
        new_ent = entity_id_map.get(link.entity_id)
        new_asset = asset_map.get(link.asset_id)
        if not new_ent or not new_asset:
            continue
        session.add(EntityAssetLink(
            id=new_id(), project_id=clone.id, entity_type=link.entity_type,
            entity_id=new_ent, asset_id=new_asset, role=link.role,
            label=link.label, position=link.position, weight=link.weight,
        ))

    # I2-C — timeline subtree (IA-R08 technical correction): timelines
    # are project-owned rows like every graph above — a duplicated
    # project must carry its edit decisions, not silently drop them.
    # Structure mirrors duplicate_timeline's semantics (tracks → clips
    # → crossfades → clip animation channels → one fresh revision
    # snapshot per cloned timeline), with clip source/scene/shot
    # references remapped into the cloned asset graph. Undo/redo
    # stacks point at revision rows that do not exist for the clone,
    # so they start empty — same as timeline.duplicate.
    from app.db.models import Timeline, TimelineClip, TimelineCrossfade, TimelineTrack
    from app.domain import anim_store as _anim_store
    from app.domain import camera_store as _cs
    from app.domain import spatial_store as _ss
    from app.domain import timeline as _tld

    # AVEP-3-I1/I3 — spatial paths copy FIRST so clip bindings (created
    # inside the loop) can be remapped after and camera specs (copied
    # next) remap their embedded path refs; cameras copy before the
    # timeline loop so shot assignments inside the loop map to fresh
    # camera identities.
    _path_idmap = _ss.copy_project_paths(session, project.id, clone.id)
    _cam_idmap = _cs.copy_project_cameras(
        session, project.id, clone.id, _path_idmap)
    session.flush()
    _all_clip_map: dict[str, str] = {}   # AVEP-3-I4 — follow targets
    _tl_idmap: dict[str, str] = {}       # AVEP-4-I1 — track bindings

    for tl in session.execute(
        select(Timeline).where(Timeline.project_id == project.id)
    ).scalars():
        ntl = Timeline(
            id=new_id(), project_id=clone.id, name=tl.name,
            description=tl.description, fps_num=tl.fps_num,
            fps_den=tl.fps_den, status=tl.status)
        session.add(ntl)
        session.flush()
        _tl_idmap[tl.id] = ntl.id
        tl_track_map: dict[str, str] = {}
        for tr in _tld.list_tracks(session, tl.id):
            ntr = TimelineTrack(
                id=new_id(), project_id=clone.id, timeline_id=ntl.id,
                kind=tr.kind, position=tr.position, name=tr.name,
                visible=tr.visible, locked=tr.locked, muted=tr.muted,
                gain_db=tr.gain_db, solo=tr.solo,
                automation_json=tr.automation_json,
                automation_interp=tr.automation_interp)
            session.add(ntr)
            tl_track_map[tr.id] = ntr.id
        session.flush()
        tl_clip_map: dict[str, str] = {}
        for c in _tld.list_clips(session, tl.id):
            nid = new_id()
            tl_clip_map[c.id] = nid
            session.add(TimelineClip(
                id=nid, project_id=clone.id, timeline_id=ntl.id,
                track_id=tl_track_map.get(c.track_id or ""),
                position=c.position, start_frames=c.start_frames,
                source_asset_id=asset_map.get(c.source_asset_id,
                                              c.source_asset_id),
                source_version_id=version_map.get(
                    c.source_version_id, c.source_version_id),
                source_sha256=c.source_sha256,
                in_frame=c.in_frame, out_frame=c.out_frame,
                src_frames=c.src_frames, src_fps_num=c.src_fps_num,
                src_fps_den=c.src_fps_den, src_duration_s=c.src_duration_s,
                src_has_audio=c.src_has_audio,
                gain_db=c.gain_db,
                fade_in_units=c.fade_in_units,
                fade_in_curve=c.fade_in_curve,
                fade_out_units=c.fade_out_units,
                fade_out_curve=c.fade_out_curve,
                automation_json=c.automation_json,
                automation_interp=c.automation_interp,
                shot_id=shot_map.get(c.shot_id or ""),
                scene_id=scene_map.get(c.scene_id or "")))
        session.flush()
        for old_id, nid in tl_clip_map.items():
            _anim_store.copy_clip_animation(
                session, clone.id, old_id, nid)
            # AVEP-3-I1 — clip bindings copy with the clip (path ids
            # are remapped to the copied paths below).
            _ss.copy_clip_spatial(session, clone.id, old_id, nid)
        _all_clip_map.update(tl_clip_map)
        for x in _tld.list_crossfades(session, tl.id):
            if (x.out_clip_id in tl_clip_map
                    and x.in_clip_id in tl_clip_map):
                session.add(TimelineCrossfade(
                    id=new_id(), project_id=clone.id, timeline_id=ntl.id,
                    out_clip_id=tl_clip_map[x.out_clip_id],
                    in_clip_id=tl_clip_map[x.in_clip_id],
                    tl_start=x.tl_start, tl_frames=x.tl_frames,
                    curve=x.curve))
        # AVEP-3-I3 — shot camera activations copy with the timeline,
        # remapped to the cloned shots + cameras.
        _cs.copy_timeline_assignments(
            session, ntl, tl.id, shot_map, _cam_idmap)
        session.flush()
        _tld.write_timeline_revision(
            session, ntl, command_id=command.id,
            summary="Duplicated with project")

    # AVEP-2-I4 — project-scoped presets duplicate to fresh
    # independent identities; shared presets are global, untouched.
    from app.domain import anim_presets
    anim_presets.copy_project_presets(session, project.id, clone.id)
    session.flush()

    # AVEP-3-I1 — clip bindings duplicated with the timeline clips
    # above remap to the copied paths (paths/cameras copied before the
    # timeline loop).
    from app.domain import spatial_store as _ss
    _ss.remap_binding_paths(session, clone.id, _path_idmap)
    session.flush()

    # AVEP-3-I4 — camera follows copy under their copied cameras;
    # target clip ids + path refs remap through the cloned maps.
    from app.domain import camera_follow_store as _cfs
    _cfs.copy_project_follows(session, project.id, clone.id,
                              _cam_idmap, _all_clip_map, _path_idmap)
    session.flush()

    # AVEP-4-I1 — tracks copy under their remapped source assets;
    # timeline/clip bindings remap through the cloned maps.
    from app.domain import tracking_store as _ts
    _track_idmap = _ts.copy_project_tracks(
        session, project.id, clone.id,
        asset_map, _tl_idmap, _all_clip_map)
    session.flush()

    # AVEP-4-I2 — masks copy under their remapped clips; binding
    # track refs remap through the cloned tracks.
    from app.domain import mask_store as _ms
    _ms.copy_project_masks(session, project.id, clone.id,
                           _all_clip_map, _track_idmap)
    session.flush()

    # AVEP-4-I3 — tracking-camera bindings copy under their remapped
    # cameras + timelines; target track/clip refs remap through the
    # cloned maps.
    from app.domain import track_camera_store as _tcs
    _tcs.copy_project_bindings(
        session, project.id, clone.id,
        _cam_idmap, _tl_idmap, _all_clip_map, _track_idmap)
    session.flush()

    # AVEP-3-I2 — project-scoped durable spatial templates duplicate to
    # fresh independent identities; shared templates are global,
    # untouched.
    from app.domain import spatial_templates as _st
    _st.copy_project_templates(session, project.id, clone.id)
    session.flush()

    session.add(
        AuditEvent(
            id=new_id(), project_id=clone.id, event_type="project.duplicated_from",
            payload_json={"source_project_id": project.id, "command_id": command.id},
        )
    )
    return clone


def _commit_anim_preset(session: Session, project: Project,
                        command: CreativeCommand, command_type: str,
                        payload: dict, audit: dict) -> None:
    """AVEP-2-I4 — governed preset library mutations. Each function
    performs its own revision/ownership/immutability checks inside the
    same command transaction; failure rolls everything back."""
    from app.domain import anim_presets as ap
    from app.domain.anim_store import AnimStoreError
    try:
        if command_type == "anim.preset.create":
            out = ap.create_preset(session, project, payload)
        elif command_type == "anim.preset.update":
            out = ap.update_preset(session, project, payload)
        elif command_type == "anim.preset.duplicate":
            out = ap.duplicate_preset(session, project, payload)
        elif command_type == "anim.preset.favorite":
            out = ap.favorite_preset(session, project, payload)
        elif command_type == "anim.preset.delete":
            out = ap.delete_preset(session, project, payload)
        else:  # pragma: no cover — dispatch is SUPPORTED_COMMANDS-bound
            raise CommandError(400, f"unsupported preset command "
                                    f"'{command_type}'")
    except KeyError:
        raise CommandError(404, "preset not found in this "
                                "project") from None
    except AnimStoreError as exc:
        raise CommandError(422, str(exc)) from exc
    audit["after"]["preset"] = out


def _commit_spatial_path(session: Session, project: Project,
                         command: CreativeCommand, command_type: str,
                         payload: dict, audit: dict) -> None:
    """AVEP-3-I1 — governed spatial-path library mutations inside the
    same command transaction; failure rolls everything back."""
    from app.domain import spatial_store as ss
    try:
        if command_type == "spatial.path.create":
            row = ss.create_path(session, project.id,
                                 str(payload.get("name") or ""),
                                 payload.get("geometry"))
            out = ss.path_state(row)
            audit["after"]["path"] = out
            return
        row = ss._path_row(session, project.id,
                           str(payload.get("path_id") or ""))
        pin = payload.get("expected_path_revision")
        if pin is not None and pin != row.revision:
            raise CommandError(
                422, "path revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
        audit["before"]["path"] = ss.path_state(row)
        if command_type == "spatial.path.update":
            out = ss.path_state(ss.update_path(
                session, row, name=payload.get("name"),
                geometry=payload.get("geometry")))
        elif command_type == "spatial.path.duplicate":
            out = ss.path_state(ss.duplicate_path(
                session, row, name=payload.get("name")))
        else:  # spatial.path.delete
            ss.delete_path(session, row)
            out = {"deleted": row.id}
        audit["after"]["path"] = out
    except ss.SpatialStoreError as exc:
        raise CommandError(422, str(exc)) from exc
    except KeyError:
        raise CommandError(
            404, "spatial path not found in this project") from None


def _commit_spatial_template(session: Session, project: Project,
                             command: CreativeCommand, command_type: str,
                             payload: dict, audit: dict) -> None:
    """AVEP-3-I2 — governed durable spatial-template mutations inside
    the same command transaction; failure rolls everything back."""
    from app.domain import spatial_templates as st
    try:
        if command_type == "spatial.template.create":
            out = st.create_template(session, project, payload)
        else:
            row = st._require_user_row(session, project.id,
                                     payload.get("template_id"))
            audit["before"]["template"] = st._row_state(row)
            if command_type == "spatial.template.update":
                out = st.update_template(session, project, payload)
            elif command_type == "spatial.template.duplicate":
                out = st.duplicate_template(session, project, payload)
            else:  # spatial.template.delete
                out = st.delete_template(session, project, payload)
        audit["after"]["template"] = out
    except st.AnimStoreError as exc:
        raise CommandError(422, str(exc)) from exc
    except KeyError:
        raise CommandError(
            404, "spatial template not found in this project") from None


def _resolve_camera_row(session: Session, project: Project,
                        payload: dict):
    from app.domain import camera_store as cs
    try:
        return cs._camera_row(session, project.id,
                              str(payload.get("camera_id") or ""))
    except KeyError:
        raise CommandError(
            404, "camera not found in this project") from None


def _camera_resolved_state(session: Session, row, command_type: str,
                           payload: dict) -> dict:
    """Preview surface for camera.* commands — the current camera
    document plus, for camera.ops, the staged effects the identical
    planner computes."""
    from app.domain import camera_store as cs
    out = cs.camera_state(row)
    if command_type == "camera.ops":
        try:
            plan = cs.plan_camera_ops(session, row,
                                      payload.get("operations"))
            out["operations"] = plan["effects"]
        except cs.CameraStoreError:
            pass  # _validate_camera already ran the same planner
    return out


def _resolve_follow_row(session: Session, project: Project,
                        payload: dict):
    from app.domain import camera_follow_store as cfs
    try:
        return cfs._follow_row(session, project.id,
                               str(payload.get("follow_id") or ""))
    except KeyError:
        raise CommandError(
            404, "camera follow not found in this project") from None


def _follow_resolved_state(session: Session, row, command_type: str,
                           payload: dict) -> dict:
    """Preview surface for camerafollow.* commands — the current
    follow document plus, for camerafollow.ops, the staged effects."""
    from app.domain import camera_follow_store as cfs
    out = cfs.follow_state(row)
    if command_type == "camerafollow.ops":
        try:
            plan = cfs.plan_follow_ops(session, row,
                                       payload.get("operations"))
            out["operations"] = plan["effects"]
        except cfs.FollowStoreError:
            pass
    return out


def _commit_camera(session: Session, project: Project,
                   command: CreativeCommand, command_type: str,
                   payload: dict, audit: dict) -> None:
    """AVEP-3-I3 — governed camera library mutations inside the same
    command transaction; failure rolls everything back."""
    from app.domain import camera_store as cs
    try:
        if command_type == "camera.create":
            row = cs.create_camera(
                session, project.id, str(payload.get("name") or ""),
                spec=payload.get("spec"),
                enabled=payload.get("enabled", True),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["camera"] = cs.camera_state(row)
            return
        row = _resolve_camera_row(session, project, payload)
        pin = payload.get("expected_camera_revision")
        if pin is not None and pin != row.revision:
            raise CommandError(
                422, "camera revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
        audit["before"]["camera"] = cs.camera_state(row)
        if command_type == "camera.update":
            out = cs.camera_state(cs.update_camera(
                session, row, name=payload.get("name"),
                spec=payload.get("spec"), enabled=payload.get("enabled"),
                command_id=command.id,
                summary=_summary(command_type, payload)))
            audit["after"]["camera"] = out
        elif command_type == "camera.duplicate":
            out = cs.camera_state(cs.duplicate_camera(
                session, row, name=payload.get("name")))
            audit["after"]["camera"] = out
        elif command_type == "camera.delete":
            cs.delete_camera(session, row)
            audit["after"]["camera"] = {"deleted": row.id}
        else:  # camera.ops
            effects = cs.commit_camera_ops(
                session, row, payload.get("operations"),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["camera"] = cs.camera_state(row)
            audit["after"]["camera_ops"] = [
                {k: e[k] for k in (
                    "op", "param", "path_id", "action", "enabled",
                    "key_id", "resolved_frame", "displaced_key_id")
                 if k in e}
                for e in effects]
    except cs.CameraStoreError as exc:
        raise CommandError(422, str(exc)) from exc


def _commit_camerafollow(session: Session, project: Project,
                         command: CreativeCommand, command_type: str,
                         payload: dict, audit: dict) -> None:
    """AVEP-3-I4 — governed camera-follow mutations inside the same
    command transaction; failure rolls everything back."""
    from app.domain import camera_follow_store as cfs
    from app.domain import camera_store as cs
    try:
        if command_type == "camerafollow.create":
            cam = _resolve_camera_row(session, project,
                                      {"camera_id":
                                       payload.get("camera_id")})
            row = cfs.create_follow(
                session, project.id, cam, spec=payload.get("spec"),
                enabled=payload.get("enabled", False),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["camera_follow"] = cfs.follow_state(row)
            return
        row = _resolve_follow_row(session, project, payload)
        pin = payload.get("expected_follow_revision")
        if pin is not None and pin != row.revision:
            raise CommandError(
                422, "follow revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
        audit["before"]["camera_follow"] = cfs.follow_state(row)
        if command_type == "camerafollow.update":
            out = cfs.follow_state(cfs.update_follow(
                session, row, spec=payload.get("spec"),
                enabled=payload.get("enabled"),
                command_id=command.id,
                summary=_summary(command_type, payload)))
            audit["after"]["camera_follow"] = out
        elif command_type == "camerafollow.duplicate":
            cam = _resolve_camera_row(session, project,
                                      {"camera_id":
                                       payload.get("camera_id")})
            dup = cfs.create_follow(
                session, project.id, cam,
                spec=cfs.follow_spec(row), enabled=row.enabled,
                command_id=command.id,
                summary="Duplicated camera follow")
            audit["after"]["camera_follow"] = cfs.follow_state(dup)
        elif command_type == "camerafollow.delete":
            cfs.delete_follow(session, row)
            audit["after"]["camera_follow"] = {"deleted": row.id}
        else:  # camerafollow.ops
            effects = cfs.commit_follow_ops(
                session, row, payload.get("operations"),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["camera_follow"] = cfs.follow_state(row)
            audit["after"]["follow_ops"] = [
                {k: e[k] for k in (
                    "op", "action", "clip_id", "field", "before",
                    "after") if k in e}
                for e in effects]
    except cfs.FollowStoreError as exc:
        raise CommandError(422, str(exc)) from exc


def _resolve_binding_row(session: Session, project: Project,
                         payload: dict):
    from app.domain import track_camera_store as tcs
    try:
        return tcs._binding_row(session, project.id,
                                str(payload.get("binding_id") or ""))
    except KeyError:
        raise CommandError(
            404, "tracking-camera binding not found in this project"
        ) from None


def _trackcamera_resolved_state(session: Session, project: Project,
                                command_type: str,
                                payload: dict) -> dict:
    """Preview surface for trackcamera.* commands — the resolved
    binding document plus, for trackcamera.ops, the staged effects
    the identical planner computes."""
    from app.domain import track_camera_store as tcs
    from app.domain import track_camera as TC
    if command_type == "trackcamera.create":
        try:
            specd = TC.validate_spec(
                payload.get("spec")
                if payload.get("spec") is not None
                else {"version": TC.SCHEMA_VERSION})
        except TC.TrackCameraError:
            specd = {}
        return {"camera_id": payload.get("camera_id"),
                "timeline_id": payload.get("timeline_id"),
                "enabled": bool(payload.get("enabled", False)),
                "targets": len(specd.get("targets") or [])}
    row = _resolve_binding_row(session, project, payload)
    out = tcs.binding_state(row)
    if command_type == "trackcamera.ops":
        try:
            plan = tcs.plan_binding_ops(session, row,
                                        payload.get("operations"))
            out["operations"] = plan["effects"]
        except tcs.TrackCameraStoreError:
            pass  # _validate_trackcamera already ran the same planner
    return out


def _commit_trackcamera(session: Session, project: Project,
                        command: CreativeCommand, command_type: str,
                        payload: dict, audit: dict) -> None:
    """AVEP-4-I3 — governed tracking-camera binding mutations inside
    the same command transaction; failure rolls everything back."""
    from app.domain import track_camera_store as tcs
    try:
        if command_type == "trackcamera.create":
            cam = _resolve_camera_row(session, project,
                                      {"camera_id":
                                       payload.get("camera_id")})
            row = tcs.create_binding(
                session, project.id, cam, spec=payload.get("spec"),
                enabled=payload.get("enabled", False),
                timeline_id=payload.get("timeline_id"),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["trackcamera"] = tcs.binding_state(row)
            return
        row = _resolve_binding_row(session, project, payload)
        pin = payload.get("expected_binding_revision")
        if pin is not None and pin != row.revision:
            raise CommandError(
                422, "binding revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
        audit["before"]["trackcamera"] = tcs.binding_state(row)
        if command_type == "trackcamera.update":
            out = tcs.binding_state(tcs.update_binding(
                session, row, spec=payload.get("spec"),
                enabled=payload.get("enabled"),
                timeline_id=(payload.get("timeline_id")
                             if "timeline_id" in payload else ...),
                command_id=command.id,
                summary=_summary(command_type, payload)))
            audit["after"]["trackcamera"] = out
        elif command_type == "trackcamera.duplicate":
            cam = _resolve_camera_row(session, project,
                                      {"camera_id":
                                       payload.get("camera_id")})
            dup = tcs.duplicate_binding(
                session, row, camera=cam, command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["trackcamera"] = tcs.binding_state(dup)
        elif command_type == "trackcamera.delete":
            tcs.delete_binding(session, row)
            audit["after"]["trackcamera"] = {"deleted": row.id}
        else:  # trackcamera.ops
            effects = tcs.commit_binding_ops(
                session, row, payload.get("operations"),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["trackcamera"] = tcs.binding_state(row)
            audit["after"]["trackcamera_ops"] = [
                {k: e[k] for k in (
                    "op", "action", "track_id", "field", "before",
                    "after") if k in e}
                for e in effects]
    except tcs.TrackCameraStoreError as exc:
        raise CommandError(422, str(exc)) from exc


def _track_resolved_state(session: Session, project: Project,
                          command_type: str, payload: dict) -> dict:
    """Preview surface for track.* commands — the current track
    document plus, for track.ops, the staged effects the identical
    planner computes; for track.run/retrack, the resolved interval +
    admission identity the job binds."""
    from app.domain import tracking_store as ts
    if command_type == "track.create":
        try:
            _, source, cid, tlid = ts._resolve_source(
                session, project.id,
                str(payload.get("source_asset_id") or ""),
                payload.get("clip_id"), payload.get("timeline_id"))
        except ts.TrackStoreError:
            source, cid, tlid = None, None, None
        return {"kind": payload.get("kind"), "source": source,
                "clip_id": cid, "timeline_id": tlid,
                "name": payload.get("name") or "",
                "enabled": bool(payload.get("enabled", False))}
    if command_type == "track.run":
        ids = [str(t) for t in (payload.get("track_ids") or [])]
        out = {"track_ids": [], "interval": None}
        for tid in ids:
            try:
                r = ts._track_row(session, project.id, tid)
                out["track_ids"].append(
                    {"id": r.id, "revision": r.revision,
                     "kind": r.kind, "name": r.name})
            except KeyError:
                pass
        if out["track_ids"]:
            r0 = ts._track_row(session, project.id, ids[0])
            src = (ts._spec_meta(r0).get("source") or {})
            ff = payload.get("from_frame")
            tf = payload.get("to_frame")
            out["interval"] = {
                "from_frame": (0 if ff is None else ff),
                "to_frame": (int(src.get("frames") or 0)
                             if tf is None else tf)}
        return out
    row = ts._track_row(session, project.id,
                        str(payload.get("track_id") or ""))
    out = ts.track_state(session, row)
    if command_type == "track.ops":
        try:
            plan = ts.plan_track_ops(session, row,
                                     payload.get("operations"))
            out["operations"] = plan["effects"]
        except ts.TrackStoreError:
            pass  # _validate_track already ran the same planner
    if command_type == "track.retrack":
        out["retrack_interval"] = {
            "from_frame": payload.get("from_frame"),
            "to_frame": payload.get("to_frame"),
            "direction": payload.get("direction", 1)}
    if command_type == "track.results.apply":
        out["apply_job_id"] = payload.get("job_id")
        try:
            prop = ts._precheck_apply(
                session, row, str(payload.get("job_id") or ""),
                payload.get("proposal_sha256"))
            out["apply_preview"] = {
                "proposal_sha256": prop.get("proposal_sha256"),
                "interval": prop.get("interval"),
                "rows": len(prop.get("observations") or [])}
        except ts.TrackStoreError:
            pass
    return out


def _mask_resolved_state(session: Session, project: Project,
                         command_type: str, payload: dict) -> dict:
    """AVEP-4-I2 — the approval-visible mask state: the resolved
    member document + stack context; mask.ops includes the staged
    op effects the identical planner computes."""
    from app.domain import mask_store as ms
    if command_type == "mask.create":
        clip = ms._clip_row(session, project.id,
                            str(payload.get("clip_id") or ""))
        return {"clip_id": clip.id, "name": payload.get("name") or "",
                "position": (len(ms.stack_rows(session, clip.id))
                             if payload.get("position") is None
                             else payload.get("position")),
                "enabled": bool(payload.get("enabled", True))}
    if command_type == "mask.reorder":
        clip = ms._clip_row(session, project.id,
                            str(payload.get("clip_id") or ""))
        rows = ms.stack_rows(session, clip.id)
        return {"clip_id": clip.id,
                "stack": [{"id": r.id, "position": r.position,
                           "revision": r.revision} for r in rows],
                "requested_order": payload.get("mask_ids")}
    row = ms._mask_row(session, project.id,
                       str(payload.get("mask_id") or ""))
    out = ms.mask_state(session, row)
    if command_type == "mask.ops":
        try:
            plan = ms.plan_mask_ops(session, row,
                                    payload.get("operations"))
            out["operations"] = plan["effects"]
        except ms.MaskStoreError:
            pass  # _validate_mask already ran the same planner
    return out


def _commit_track(session: Session, project: Project,
                  command: CreativeCommand, command_type: str,
                  payload: dict, audit: dict) -> None:
    """AVEP-4-I1 — governed tracking mutations inside the same
    command transaction; failure rolls everything back."""
    from app.domain import tracking_store as ts
    try:
        if command_type == "track.create":
            row = ts.create_track(
                session, project.id,
                kind=str(payload.get("kind") or "point"),
                source_asset_id=str(
                    payload.get("source_asset_id") or ""),
                anchor=payload.get("anchor"),
                clip_id=payload.get("clip_id"),
                timeline_id=payload.get("timeline_id"),
                method=payload.get("method"),
                name=str(payload.get("name") or ""),
                enabled=payload.get("enabled", False),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["track"] = ts.track_state(session, row)
            return
        row = ts._track_row(session, project.id,
                            str(payload.get("track_id") or ""))
        pin = payload.get("expected_track_revision")
        if pin is not None and pin != row.revision:
            raise CommandError(
                422, "track revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
        if command_type == "track.update":
            audit["before"]["track"] = ts.track_state(session, row)
            out = ts.track_state(session, ts.update_track(
                session, row, method=payload.get("method"),
                name=payload.get("name"),
                enabled=payload.get("enabled"),
                command_id=command.id,
                summary=_summary(command_type, payload)))
            audit["after"]["track"] = out
        elif command_type == "track.duplicate":
            dup = ts.duplicate_track(
                session, row, name=payload.get("name"),
                command_id=command.id)
            audit["after"]["track"] = ts.track_state(session, dup)
        elif command_type == "track.delete":
            ts.delete_track(session, row)
            audit["after"]["track"] = {"deleted": row.id}
        elif command_type == "track.results.apply":
            audit["before"]["track"] = ts.track_state(session, row)
            applied, before_rows = ts.apply_track_results(
                session, row, job_id=str(payload.get("job_id") or ""),
                expected_track_revision=pin,
                proposal_sha256=payload.get("proposal_sha256"),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["before"]["track_obs"] = before_rows
            audit["after"]["track"] = ts.track_state(session, row)
            audit["after"]["track_apply"] = applied
        else:  # track.ops
            audit["before"]["track"] = ts.track_state(session, row)
            effects, before_rows = ts.commit_track_ops(
                session, row, payload.get("operations"),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["before"]["track_obs"] = before_rows
            audit["after"]["track"] = ts.track_state(session, row)
            audit["after"]["track_ops"] = effects
    except ts.TrackStoreError as exc:
        raise CommandError(422, str(exc)) from exc
    except KeyError as exc:
        raise CommandError(404, "track not found in this project"
                           ) from exc


def _commit_mask(session: Session, project: Project,
                 command: CreativeCommand, command_type: str,
                 payload: dict, audit: dict) -> None:
    """AVEP-4-I2 — governed mask mutations inside the same command
    transaction; failure rolls everything back."""
    from app.domain import mask_store as ms
    try:
        if command_type == "mask.create":
            row = ms.create_mask(
                session, project.id,
                clip_id=str(payload.get("clip_id") or ""),
                shape=payload.get("shape"),
                name=str(payload.get("name") or ""),
                position=payload.get("position"),
                enabled=payload.get("enabled", True),
                opacity=payload.get("opacity"),
                feather=payload.get("feather"),
                expansion=payload.get("expansion"),
                inverted=payload.get("inverted"),
                op=payload.get("op"),
                animation=payload.get("animation"),
                binding=payload.get("binding"),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["mask"] = ms.mask_state(session, row)
            return
        if command_type == "mask.reorder":
            clip = ms._clip_row(session, project.id,
                                str(payload.get("clip_id") or ""))
            before = [{"id": r.id, "position": r.position}
                      for r in ms.stack_rows(session, clip.id)]
            audit["before"]["mask_stack"] = before
            ms.reorder_stack(session, project.id, clip.id,
                             payload.get("mask_ids") or [])
            audit["after"]["mask_stack"] = [
                {"id": r.id, "position": r.position}
                for r in ms.stack_rows(session, clip.id)]
            return
        row = ms._mask_row(session, project.id,
                           str(payload.get("mask_id") or ""))
        pin = payload.get("expected_mask_revision")
        if pin is not None and pin != row.revision:
            raise CommandError(
                422, "mask revision conflict: expected "
                     f"{pin}, current {row.revision} — refresh and "
                     "re-preview")
        if command_type == "mask.update":
            audit["before"]["mask"] = ms.mask_state(session, row)
            out = ms.mask_state(session, ms.update_mask(
                session, row, name=payload.get("name"),
                enabled=payload.get("enabled"),
                shape=payload.get("shape"),
                opacity=payload.get("opacity"),
                feather=payload.get("feather"),
                expansion=payload.get("expansion"),
                inverted=payload.get("inverted"),
                op=payload.get("op"),
                animation=payload.get("animation"),
                binding=payload.get("binding"),
                command_id=command.id,
                summary=_summary(command_type, payload)))
            audit["after"]["mask"] = out
        elif command_type == "mask.duplicate":
            dup = ms.duplicate_mask(
                session, row, name=payload.get("name"),
                command_id=command.id)
            audit["after"]["mask"] = ms.mask_state(session, dup)
        elif command_type == "mask.delete":
            ts_state = ms.mask_state(session, row)
            audit["before"]["mask"] = ts_state
            ms.delete_mask(session, row)
            audit["after"]["mask"] = {"deleted": row.id}
        else:  # mask.ops
            audit["before"]["mask"] = ms.mask_state(session, row)
            effects, meta = ms.commit_mask_ops(
                session, row, payload.get("operations"),
                command_id=command.id,
                summary=_summary(command_type, payload))
            audit["after"]["mask"] = ms.mask_state(session, row)
            audit["after"]["mask_ops"] = effects
    except ms.MaskStoreError as exc:
        raise CommandError(422, str(exc)) from exc
    except KeyError as exc:
        raise CommandError(404, "mask not found in this project"
                           ) from exc


def _inspect_reference_image(session: Session, asset_id: str, storage) -> None:
    """C3-D1 — byte-level safe-decode gate for visual reference links.
    Reads at most MAX_IMAGE_BYTES+1 of the current asset bytes and runs
    the same inspection a provider image must pass; ImageRejected
    becomes a 422."""
    from app.domain import image_safety
    from app.db.models import Asset

    asset = session.get(Asset, asset_id)
    if asset is None:
        raise CommandError(404, "asset not found in this project")
    if storage is None:
        raise CommandError(500, "storage unavailable for image validation")
    path = storage.asset_path(session, asset)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise CommandError(422, f"asset bytes unreadable: {exc}") from exc
    try:
        image_safety.inspect_image(data[:image_safety.MAX_IMAGE_BYTES + 1])
    except image_safety.ImageRejected as exc:
        raise CommandError(422, f"reference image rejected: {exc}") from exc


def _commit_storyboard(session: Session, project: Project, command: CreativeCommand,
                       command_type: str, payload: dict, audit: dict,
                       storage=None) -> None:
    """Scene/shot/cast/entity-asset mutations. Cast ops also bump the parent
    scene/shot revision so history shows cast changes."""
    from app.db.models import EntityAssetLink

    def scene() -> "object":
        try:
            return sb.get_scene(session, payload.get("scene_id") or "", project.id)
        except KeyError:
            raise CommandError(404, "scene not found in this project") from None

    def shot() -> "object":
        try:
            return sb.get_shot(session, payload.get("shot_id") or "", project.id)
        except KeyError:
            raise CommandError(404, "shot not found in this project") from None

    def character() -> "object":
        try:
            return sb.get_character(session, payload.get("character_id") or "", project.id)
        except KeyError:
            raise CommandError(404, "character not found in this project") from None

    if command_type == "scene.create":
        s = sb.create_scene(
            session, project.id,
            title=payload["title"], description=payload.get("description", ""),
            intent=payload.get("intent", ""), world_id=payload.get("world_id"),
            location_id=payload.get("location_id"), continuity=payload.get("continuity"),
            command_id=command.id,
        )
        audit["after"]["scene_id"] = s.id
        return

    if command_type == "shot.create":
        sc = scene()
        sh = sb.create_shot(
            session, sc,
            title=payload.get("title", ""), shot_type=payload.get("shot_type", "medium"),
            description=payload.get("description", ""), intent=payload.get("intent", ""),
            prompt=payload.get("prompt", ""), duration_sec=payload.get("duration_sec", 0.0),
            location_id=payload.get("location_id"), continuity=payload.get("continuity"),
            command_id=command.id,
        )
        # C4-B — creation-time generation bindings follow the same
        # validation as shot.update (validated in _check_shot_bindings).
        if payload.get("reference_set_id") is not None \
                or payload.get("source_asset_id") is not None \
                or payload.get("planning") is not None:
            try:
                sb.update_shot(
                    session, sh, fields={},
                    reference_set_id=payload.get("reference_set_id", ...),
                    source_asset_id=payload.get("source_asset_id", ...),
                    planning=payload.get("planning"),
                    command_id=command.id,
                    change_summary="Bound generation references",
                )
            except KeyError as exc:
                raise CommandError(404, str(exc).strip("'")) from None
            except ValueError as exc:
                raise CommandError(422, str(exc)) from None
        audit["after"]["shot_id"] = sh.id
        return

    if command_type == "character.duplicate":
        c = character()
        dup = sb.duplicate_character(session, c, name=payload.get("name"), command_id=command.id)
        audit["after"]["character_id"] = dup.id
        return

    if command_type == "entity.assets.link":
        role = payload.get("role", "reference")
        if role in sb.ENTITY_ASSET_IMAGE_ROLES:
            # C3-D1 — byte-level safe-decode gate at commit (preview
            # validated kind only): the linked bytes must survive
            # format/size/pixel inspection like any provider image.
            _inspect_reference_image(session, payload["asset_id"], storage)
        link = sb.link_entity_asset(
            session, project.id,
            entity_type=payload["entity_type"], entity_id=payload["entity_id"],
            asset_id=payload["asset_id"], role=role,
            label=payload.get("label", ""),
            weight=(payload["weight"] if "weight" in payload else sb._UNSET),
            set_id=(payload["set_id"] if "set_id" in payload else sb._UNSET),
        )
        audit["after"]["link_id"] = link.id
        return
    if command_type == "entity.assets.unlink":
        link = session.get(EntityAssetLink, payload.get("link_id") or "")
        if link is None or link.project_id != project.id:
            raise CommandError(404, "link not found in this project")
        audit["before"]["link"] = sb._cols(link)
        session.delete(link)
        return
    if command_type == "entity.assets.update":
        audit["before"]["link"] = sb._cols(
            session.get(EntityAssetLink, payload["link_id"]))
        link = sb.update_entity_asset_link(
            session, project.id, payload["link_id"],
            label=(payload["label"] if "label" in payload else sb._UNSET),
            weight=(payload["weight"] if "weight" in payload else sb._UNSET),
            set_id=(payload["set_id"] if "set_id" in payload else sb._UNSET))
        audit["after"]["link"] = sb._cols(link)
        return
    # ---- C4-A: reference sets ----
    if command_type == "refset.create":
        c = character()
        rs = sb.create_refset(
            session, project.id, c,
            name=payload["name"].strip(),
            seed=payload.get("seed"),
            notes=payload.get("notes") or "")
        audit["after"]["set_id"] = rs.id
        return
    if command_type == "refset.update":
        rs = sb.get_refset(session, payload["set_id"], project.id)
        audit["before"]["set"] = sb._cols(rs)
        for f in ("name", "seed", "notes"):
            if f in payload:
                setattr(rs, f, payload[f])
        rs.revision += 1
        session.flush()
        audit["after"]["set"] = sb._cols(rs)
        return
    if command_type == "refset.delete":
        rs = sb.get_refset(session, payload["set_id"], project.id)
        audit["before"]["set"] = sb._cols(rs)
        sb.delete_refset(session, rs)
        audit["after"]["set_id"] = rs.id
        return
    if command_type == "entity.assets.reorder":
        audit["before"]["order"] = [
            l.id for l in sb.list_entity_assets(
                session, project.id,
                entity_type=payload["entity_type"],
                entity_id=payload["entity_id"])]
        try:
            links = sb.reorder_entity_asset_links(
                session, project.id,
                entity_type=payload["entity_type"],
                entity_id=payload["entity_id"],
                ordered_link_ids=payload["ordered_link_ids"],
                set_id=payload.get("set_id"))
        except ValueError as exc:
            raise CommandError(422, str(exc)) from exc
        audit["after"]["order"] = [l.id for l in links]
        return

    # --- scene-level ops ---
    if command_type == "scene.update":
        s = scene()
        fields = {f: payload[f] for f in sb.SCENE_FIELDS if f in payload}
        try:
            before = sb.update_scene(
                session, s, fields=fields,
                world_id=payload.get("world_id", ...), location_id=payload.get("location_id", ...),
                continuity=payload.get("continuity"), command_id=command.id,
                change_summary=payload.get("change_summary") or "Updated scene",
            )
        except KeyError as exc:
            raise CommandError(404, str(exc).strip("'")) from None
        audit["before"]["snapshot"] = before
        audit["after"]["scene_id"] = s.id
        return
    if command_type in ("scene.archive", "scene.unarchive"):
        s = scene()
        before_status = sb.set_scene_archived(
            session, s, archived=(command_type == "scene.archive"), command_id=command.id,
        )
        audit["before"]["status"] = before_status
        audit["after"]["scene_id"] = s.id
        return
    if command_type == "scene.revert":
        s = scene()
        try:
            sb.revert_scene(session, s, int(payload["to_revision"]), command_id=command.id)
        except KeyError:
            raise CommandError(404, "revision not found") from None
        audit["after"]["scene_id"] = s.id
        audit["after"]["reverted_to"] = int(payload["to_revision"])
        return
    if command_type == "scene.duplicate":
        s = scene()
        dup = sb.duplicate_scene(session, s, title=payload.get("title"), command_id=command.id)
        audit["after"]["scene_id"] = dup.id
        return
    if command_type == "scene.move":
        s = scene()
        before = sb.move_scene(session, s, int(payload.get("to_index", 0)), command_id=command.id)
        audit["before"]["scene_move"] = before
        audit["after"]["scene_id"] = s.id
        return

    # --- scene cast ---
    if command_type.startswith("scene.cast."):
        s = scene()
        c = character()
        if command_type == "scene.cast.assign":
            try:
                row = sb.scene_cast_assign(
                    session, s, c, role=payload.get("role", ""), notes=payload.get("notes"),
                )
            except ValueError as exc:
                raise CommandError(409, str(exc)) from None
            audit["after"]["cast_row"] = sb._cols(row)
            summary = f"Cast {c.name} in scene"
        elif command_type == "scene.cast.update":
            audit["before"]["cast_row"] = sb._cols(
                _scene_cast_row(session, s.id, c.id))
            row = sb.scene_cast_update(
                session, s, c.id,
                role=payload.get("role"), notes=payload.get("notes"),
                position=payload.get("position"),
            )
            audit["after"]["cast_row"] = sb._cols(row)
            summary = f"Updated {c.name}'s scene role"
        else:  # remove
            audit["before"]["cast_row"] = sb._cols(
                _scene_cast_row(session, s.id, c.id))
            sb.scene_cast_remove(session, s, c.id)
            summary = f"Removed {c.name} from scene cast"
        s.revision += 1
        s.updated_at = utcnow()
        session.flush()
        sb.write_scene_revision(session, s, command_id=command.id, summary=summary)
        return

    # --- shot-level ops ---
    if command_type == "shot.update":
        sh = shot()
        fields = {f: payload[f] for f in sb.SHOT_FIELDS if f in payload}
        try:
            before = sb.update_shot(
                session, sh, fields=fields,
                location_id=payload.get("location_id", ...),
                thumbnail_asset_id=payload.get("thumbnail_asset_id", ...),
                reference_set_id=payload.get("reference_set_id", ...),
                source_asset_id=payload.get("source_asset_id", ...),
                continuity=payload.get("continuity"),
                planning=payload.get("planning"), command_id=command.id,
                change_summary=payload.get("change_summary") or "Updated shot",
            )
        except KeyError as exc:
            raise CommandError(404, str(exc).strip("'")) from None
        except ValueError as exc:
            raise CommandError(422, str(exc)) from None
        audit["before"]["snapshot"] = before
        audit["after"]["shot_id"] = sh.id
        return
    if command_type in ("shot.archive", "shot.unarchive"):
        sh = shot()
        before_status = sb.set_shot_archived(
            session, sh, archived=(command_type == "shot.archive"), command_id=command.id,
        )
        audit["before"]["status"] = before_status
        audit["after"]["shot_id"] = sh.id
        return
    if command_type == "shot.revert":
        sh = shot()
        try:
            sb.revert_shot(session, sh, int(payload["to_revision"]), command_id=command.id)
        except KeyError:
            raise CommandError(404, "revision not found") from None
        audit["after"]["shot_id"] = sh.id
        audit["after"]["reverted_to"] = int(payload["to_revision"])
        return
    if command_type == "shot.duplicate":
        sh = shot()
        dup = sb.duplicate_shot(session, sh, title=payload.get("title"), command_id=command.id)
        audit["after"]["shot_id"] = dup.id
        return
    if command_type == "shot.move":
        sh = shot()
        before = sb.move_shot(
            session, sh, int(payload.get("to_index", 0)),
            to_scene_id=payload.get("to_scene_id"), command_id=command.id,
        )
        audit["before"]["shot_move"] = before
        audit["after"]["shot_id"] = sh.id
        return

    # --- shot cast ---
    if command_type.startswith("shot.cast."):
        sh = shot()
        c = character()
        if command_type == "shot.cast.assign":
            try:
                row = sb.shot_cast_assign(session, sh, c, state=payload.get("state") or {})
            except ValueError as exc:
                raise CommandError(409, str(exc)) from None
            audit["after"]["cast_row"] = sb._cols(row)
            summary = f"Cast {c.name} in shot"
        elif command_type == "shot.cast.update":
            audit["before"]["cast_row"] = sb._cols(
                _shot_cast_row(session, sh.id, c.id))
            try:
                row = sb.shot_cast_update(session, sh, c.id, state=payload.get("state") or {})
            except KeyError as exc:
                raise CommandError(404, str(exc)) from None
            audit["after"]["cast_row"] = sb._cols(row)
            summary = f"Updated {c.name}'s shot state"
        else:  # remove
            audit["before"]["cast_row"] = sb._cols(
                _shot_cast_row(session, sh.id, c.id))
            sb.shot_cast_remove(session, sh, c.id)
            summary = f"Removed {c.name} from shot cast"
        sh.revision += 1
        sh.updated_at = utcnow()
        session.flush()
        sb.write_shot_revision(session, sh, command_id=command.id, summary=summary)
        return

    raise CommandError(422, f"unsupported command_type '{command_type}'")


def _commit_keyframe(session: Session, project: Project,
                     command: CreativeCommand, command_type: str,
                     payload: dict, audit: dict) -> None:
    """A3 — keyframe mutations. Every op stores the before-snapshot so
    undo restores fields exactly (same contract as shot ops)."""
    from app.domain import keyframes as kd

    try:
        if command_type == "keyframe.create":
            row = kd.create_keyframe(
                session, project.id, payload, command_id=command.id)
            audit["after"]["keyframe_id"] = row.id
            audit["after"]["shot_id"] = row.shot_id
            return
        kf = _get_keyframe(session, project, payload)
        audit["before"]["snapshot"] = kd.keyframe_snapshot(kf)
        audit["after"]["keyframe_id"] = kf.id
        audit["after"]["shot_id"] = kf.shot_id
        if command_type == "keyframe.update":
            kd.update_keyframe(
                session, project.id, payload, command_id=command.id)
        elif command_type in ("keyframe.archive", "keyframe.unarchive"):
            kd.archive_keyframe(
                session, project.id, payload,
                archive=(command_type == "keyframe.archive"),
                command_id=command.id)
        elif command_type == "keyframe.revert":
            from app.db.models import EntityRevision
            rev = session.execute(
                select(EntityRevision).where(
                    EntityRevision.entity_type == "keyframe",
                    EntityRevision.entity_id == kf.id,
                    EntityRevision.revision == int(payload["to_revision"]))
            ).scalar_one_or_none()
            if rev is None:
                raise CommandError(404, "revision not found")
            kd.revert_keyframe(
                session, project.id, kf.id, rev.snapshot_json)
            kd.write_keyframe_revision(
                session, kf, command_id=command.id,
                summary=f"Reverted to r{payload['to_revision']}")
            audit["after"]["reverted_to"] = int(payload["to_revision"])
        elif command_type == "keyframe.compose":
            # Draft → apply: the proposal was already exposed at
            # preview (resolved_draft); commit recomputes so the
            # applied text always reflects current state.
            draft = kd.compose_draft(session, project, kf.id)
            upd = dict(payload)
            upd["prompt"] = draft["prompt"]
            upd["compose"] = True
            kd.update_keyframe(
                session, project.id, upd, command_id=command.id)
            audit["after"]["draft"] = {
                "prompt": draft["prompt"],
                "prompt_sha256": draft["prompt_sha256"],
                "sections": draft["sections"],
            }
        elif command_type == "keyframe.result":
            kd.apply_result(
                session, project.id, payload, command_id=command.id)
        elif command_type == "keyframe.pin":
            shot = session.get(Shot, kf.shot_id)
            if shot is None or shot.project_id != project.id:
                raise CommandError(404, "shot not found")
            from app.domain import storyboard as sb
            before = sb.update_shot(
                session, shot, fields={},
                thumbnail_asset_id=kf.result_asset_id,
                command_id=command.id,
                change_summary="Pinned keyframe result")
            audit["before"]["shot_snapshot"] = before
        else:
            raise CommandError(422, f"unsupported command_type '{command_type}'")
    except ValueError as exc:
        raise CommandError(422, str(exc)) from None
    except KeyError as exc:
        raise CommandError(404, str(exc).strip("'")) from None


def _commit_clip(session: Session, project: Project, command,
                 command_type: str, payload: dict, audit: dict) -> None:
    """A4 — motion-clip mutations. Every op stores the before-snapshot
    so undo restores fields exactly (same contract as keyframes)."""
    from app.domain import motion_clips as mc

    try:
        if command_type == "clip.create":
            row = mc.create_clip(
                session, project.id, payload, command_id=command.id)
            audit["after"]["clip_id"] = row.id
            audit["after"]["shot_id"] = row.shot_id
            return
        c = _get_clip(session, project, payload)
        audit["before"]["snapshot"] = mc.clip_snapshot(c)
        audit["after"]["clip_id"] = c.id
        audit["after"]["shot_id"] = c.shot_id
        if command_type == "clip.update":
            mc.update_clip(
                session, project.id, payload, command_id=command.id)
        elif command_type in ("clip.archive", "clip.unarchive"):
            mc.archive_clip(
                session, project.id, payload,
                archive=(command_type == "clip.archive"),
                command_id=command.id)
        elif command_type == "clip.revert":
            from app.db.models import EntityRevision
            rev = session.execute(
                select(EntityRevision).where(
                    EntityRevision.entity_type == "motion_clip",
                    EntityRevision.entity_id == c.id,
                    EntityRevision.revision == int(payload["to_revision"]))
            ).scalar_one_or_none()
            if rev is None:
                raise CommandError(404, "revision not found")
            mc.revert_clip(
                session, project.id, c.id, rev.snapshot_json)
            mc.write_clip_revision(
                session, c, command_id=command.id,
                summary=f"Reverted to r{payload['to_revision']}")
            audit["after"]["reverted_to"] = int(payload["to_revision"])
        elif command_type == "clip.compose":
            # Draft → apply: the proposal was exposed at preview
            # (resolved_draft); commit recomputes so the applied text
            # always reflects current state.
            draft = mc.compose_draft(session, project, c.id)
            upd = dict(payload)
            upd["prompt"] = draft["prompt"]
            upd["compose"] = True
            mc.update_clip(
                session, project.id, upd, command_id=command.id)
            audit["after"]["draft"] = {
                "prompt": draft["prompt"],
                "prompt_sha256": draft["prompt_sha256"],
                "sections": draft["sections"],
            }
        elif command_type == "clip.result":
            mc.apply_result(
                session, project.id, payload, command_id=command.id)
        else:
            raise CommandError(422, f"unsupported command_type '{command_type}'")
    except ValueError as exc:
        raise CommandError(422, str(exc)) from None
    except KeyError as exc:
        raise CommandError(404, str(exc).strip("'")) from None


def _commit_dialogue(session: Session, project: Project, command,
                     command_type: str, payload: dict,
                     audit: dict) -> None:
    """A5 — dialogue-segment mutations. Same before-snapshot undo
    contract as keyframes/clips; `dialogue.place` delegates to the
    timeline's own insert path so its undo rides the timeline undo
    stack, not entity undo."""
    from app.domain import dialogue as dlg

    try:
        if command_type == "dialogue.create":
            row = dlg.create_segment(
                session, project.id, payload, command_id=command.id)
            audit["after"]["segment_id"] = row.id
            audit["after"]["sp_scene_id"] = row.sp_scene_id
            audit["after"]["shot_id"] = row.shot_id
            return
        d = _get_segment(session, project, payload)
        audit["before"]["snapshot"] = dlg.segment_snapshot(d)
        audit["after"]["segment_id"] = d.id
        if command_type == "dialogue.update":
            dlg.update_segment(
                session, project.id, payload, command_id=command.id)
        elif command_type in ("dialogue.archive", "dialogue.unarchive"):
            dlg.archive_segment(
                session, project.id, payload,
                archive=(command_type == "dialogue.archive"),
                command_id=command.id)
        elif command_type == "dialogue.revert":
            from app.db.models import EntityRevision
            rev = session.execute(
                select(EntityRevision).where(
                    EntityRevision.entity_type == "dialogue_segment",
                    EntityRevision.entity_id == d.id,
                    EntityRevision.revision == int(payload["to_revision"]))
            ).scalar_one_or_none()
            if rev is None:
                raise CommandError(404, "revision not found")
            dlg.revert_segment(
                session, project.id, d.id, rev.snapshot_json)
            dlg.write_segment_revision(
                session, d, command_id=command.id,
                summary=f"Reverted to r{payload['to_revision']}")
            audit["after"]["reverted_to"] = int(payload["to_revision"])
        elif command_type == "dialogue.result":
            dlg.apply_result(
                session, project.id, payload, command_id=command.id)
        elif command_type == "dialogue.place":
            # Existing timeline insertion path — same lane/kind/trim/
            # overlap validation timeline.clip.insert runs, on the
            # resolved audio lane. Undo rides the timeline undo stack.
            from app.domain import timeline as tld
            if d.status != "active":
                raise CommandError(
                    422, "cannot place an archived dialogue segment")
            if not d.result_asset_id:
                raise CommandError(
                    422, "dialogue segment has no audio result — "
                         "generate first")
            tl = _get_timeline(session, project, payload)
            trk = _dialogue_lane(session, project, tl,
                                 payload.get("track_id"))
            try:
                clip_row = tld.insert_clip(
                    session, tl, project_id=project.id,
                    asset_id=d.result_asset_id, version_id=None,
                    in_frame=payload.get("in_frame"),
                    out_frame=payload.get("out_frame"),
                    position=None,
                    shot_id=d.shot_id, scene_id=d.scene_id,
                    allow_duplicate=bool(
                        payload.get("allow_duplicate")),
                    track_id=trk.id,
                    start_frames=payload.get("start_frames"),
                    ripple_scope=payload.get("ripple_scope"),
                    command_id=command.id)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from None
            except KeyError as exc:
                raise CommandError(404, str(exc).strip("'")) from None
            audit["after"]["timeline_clip_id"] = clip_row.id
            audit["after"]["timeline_id"] = tl.id
            audit["after"]["track_id"] = trk.id
        else:
            raise CommandError(422, f"unsupported command_type '{command_type}'")
    except ValueError as exc:
        raise CommandError(422, str(exc)) from None
    except KeyError as exc:
        raise CommandError(404, str(exc).strip("'")) from None


def _commit_assembly(session: Session, project: Project, command,
                     command_type: str, payload: dict,
                     audit: dict) -> None:
    """A6 — first-cut assembly mutations. Plan rows version like other
    entities; apply delegates to the timeline's own insert/remove path
    so its undo rides the timeline undo stack as one collapsed step."""
    from app.domain import assembly as asm

    try:
        if command_type == "assembly.plan":
            tl = _get_timeline(session, project, payload)
            existing = asm.plan_for_timeline(session, project.id, tl.id)
            audit["before"]["snapshot"] = (
                asm.plan_snapshot(session, existing)
                if existing is not None else None)
            plan = asm.persist_plan(
                session, project.id, tl, name=payload.get("name"),
                command_id=command.id)
            asm.write_plan_revision(
                session, plan, command_id=command.id,
                summary="Computed first-cut plan")
            audit["after"]["plan_id"] = plan.id
            audit["after"]["items"] = (
                plan.plan_json.get("counts") or {})
            return
        plan = _get_plan(session, project, payload)
        if command_type == "assembly.apply":
            audit["before"]["snapshot"] = asm.plan_snapshot(
                session, plan)
            stats = asm.apply_plan(
                session, project.id, plan,
                resolve_conflicts=payload.get("resolve_conflicts")
                or "skip",
                replace_keys=payload.get("replace_keys"),
                command_id=command.id)
            if not stats.get("idempotent"):
                asm.write_plan_revision(
                    session, plan, command_id=command.id,
                    summary="Applied first-cut assembly")
            audit["after"]["plan_id"] = plan.id
            audit["after"]["apply"] = stats
            return
        if command_type == "assembly.review":
            rows = {it.id: it for it in asm.plan_items(session, plan.id)}
            audit["before"]["snapshot"] = {
                "items": {iid: {"review_status": it.review_status,
                                "notes": it.notes}
                          for iid, it in rows.items()}}
            audit["before"]["plan_revision"] = plan.revision
            touched = asm.review_items(
                session, plan,
                item_ids=payload.get("item_ids"),
                scene_id=payload.get("scene_id"),
                shot_id=payload.get("shot_id"),
                status=payload["status"],
                note=payload.get("note"),
                command_id=command.id)
            plan.revision += 1
            asm.write_plan_revision(
                session, plan, command_id=command.id,
                summary=f"Reviewed {len(touched)} item(s) — "
                        f"{payload['status']}")
            audit["after"]["plan_id"] = plan.id
            audit["after"]["touched"] = touched
            return
        if command_type == "assembly.revert":
            from app.db.models import EntityRevision
            rev = session.execute(
                select(EntityRevision).where(
                    EntityRevision.entity_type == "assembly_plan",
                    EntityRevision.entity_id == plan.id,
                    EntityRevision.revision == int(
                        payload["to_revision"]))
            ).scalar_one_or_none()
            if rev is None:
                raise CommandError(404, "revision not found")
            audit["before"]["snapshot"] = asm.plan_snapshot(
                session, plan)
            asm.restore_plan(session, plan, rev.snapshot_json)
            asm.write_plan_revision(
                session, plan, command_id=command.id,
                summary=f"Reverted to r{payload['to_revision']}")
            audit["after"]["plan_id"] = plan.id
            audit["after"]["reverted_to"] = int(payload["to_revision"])
            return
        raise CommandError(422, f"unsupported command_type '{command_type}'")
    except ValueError as exc:
        raise CommandError(422, str(exc)) from None
    except KeyError as exc:
        raise CommandError(404, str(exc).strip("'")) from None


def _commit_screenplay(session: Session, project: Project,
                       command: CreativeCommand, command_type: str,
                       payload: dict, audit: dict) -> None:
    """A1 — screenplay CRUD + deterministic shot-list scaffold/sync.

    Screenplay document state versions as one entity (entity_type
    'screenplay'); scaffold/sync additionally write the touched
    scenes' and shots' own revisions so existing storyboard
    revert/history stays correct. Nothing destructive applies without
    an explicit per-shot approval id list in the payload."""

    def sp():
        return _get_screenplay(session, project, payload)

    def sps():
        return _get_sp_scene(session, project, payload)

    if command_type == "screenplay.create":
        row = spd.create_screenplay(
            session, project.id, title=payload["title"],
            description=payload.get("description", ""),
            metadata=payload.get("metadata"), command_id=command.id)
        audit["after"]["screenplay_id"] = row.id
        return

    if command_type == "screenplay.update":
        fields = {f: payload[f] for f in spd.SCREENPLAY_FIELDS if f in payload}
        try:
            spd.update_screenplay(
                session, sp(), fields=fields,
                metadata=payload.get("metadata"), command_id=command.id,
                change_summary=payload.get("change_summary")
                or "Updated screenplay")
        except KeyError as exc:
            raise CommandError(404, str(exc).strip("'")) from None
        return

    if command_type in ("screenplay.archive", "screenplay.unarchive"):
        spd.set_screenplay_archived(
            session, sp(),
            archived=command_type == "screenplay.archive",
            command_id=command.id)
        return

    if command_type == "screenplay.move":
        spd.move_screenplay(session, sp(), int(payload.get("to_index") or 0),
                            command_id=command.id)
        return

    if command_type == "screenplay.revert":
        try:
            spd.revert_screenplay(
                session, sp(), int(payload["to_revision"]),
                command_id=command.id)
        except KeyError:
            raise CommandError(404, "revision not found") from None
        audit["after"]["reverted_to"] = int(payload["to_revision"])
        return

    if command_type == "screenplay_scene.create":
        try:
            row = spd.create_sp_scene(
                session, sp(), heading=payload.get("heading", ""),
                action=payload.get("action", ""),
                notes=payload.get("notes", ""),
                location_id=payload.get("location_id"),
                scene_id=payload.get("scene_id"),
                position=payload.get("position"),
                command_id=command.id)
        except KeyError as exc:
            raise CommandError(404, str(exc).strip("'")) from None
        audit["after"]["sp_scene_id"] = row.id
        return

    if command_type == "screenplay_scene.update":
        parent = session.get(spd.Screenplay, sps().screenplay_id)
        fields = {f: payload[f] for f in spd.SP_SCENE_FIELDS if f in payload}
        try:
            if "elements" in payload:
                spd.set_sp_scene_elements(
                    session, parent, sps(), payload["elements"],
                    command_id=command.id,
                    change_summary=payload.get("change_summary")
                    or "Updated screenplay scene elements")
            spd.update_sp_scene(
                session, parent, sps(), fields=fields,
                location_id=payload.get("location_id", ...),
                scene_id=payload.get("scene_id", ...),
                command_id=command.id,
                change_summary=payload.get("change_summary")
                or "Updated screenplay scene")
        except KeyError as exc:
            raise CommandError(404, str(exc).strip("'")) from None
        except ValueError as exc:
            raise CommandError(422, str(exc)) from None
        return

    if command_type == "screenplay_scene.delete":
        parent = session.get(spd.Screenplay, sps().screenplay_id)
        audit["before"]["sp_scene_id"] = payload.get("sp_scene_id")
        spd.delete_sp_scene(session, parent, sps(), command_id=command.id)
        return

    if command_type == "screenplay_scene.move":
        spd.move_sp_scene(session, sps(), int(payload.get("to_index") or 0),
                          command_id=command.id)
        return

    if command_type in ("shotlist.scaffold", "shotlist.sync"):
        batch = spd.apply_shotlist(
            session, project.id, sp().id,
            approve_overwrite=payload.get("approve_overwrite") or [],
            approve_remove=payload.get("approve_remove") or [],
            command_id=command.id)
        audit["after"]["batch"] = batch
        audit["after"]["mode"] = command_type.split(".")[1]
        return

    if command_type in ("shotlist.undo", "shotlist.redo"):
        cmds, undone, redone = _shotlist_history(session, project)
        if command_type == "shotlist.undo":
            for c in cmds:
                if c.command_type in ("shotlist.scaffold", "shotlist.sync") \
                        and c.id not in undone:
                    batch = _shotlist_batch_of(session, c)
                    result = spd.undo_shotlist(
                        session, project.id, batch, command_id=command.id)
                    audit["after"]["undone_command_id"] = c.id
                    audit["after"]["batch"] = batch
                    audit["after"]["undone"] = result
                    return
            raise CommandError(409, "nothing to undo — no shot-list "
                                    "apply is outstanding")
        for c in cmds:
            if c.command_type == "shotlist.undo" and c.id not in redone:
                batch = _shotlist_batch_of(session, c)
                result = spd.redo_shotlist(
                    session, project.id, batch, command_id=command.id)
                audit["after"]["redone_undo_id"] = c.id
                audit["after"]["batch"] = batch
                audit["after"]["redone"] = result
                return
        raise CommandError(409, "nothing to redo — no shot-list undo "
                                "is outstanding")


def _shotlist_history(session: Session, project: Project):
    """Committed shotlist.* commands newest-first, plus the sets of
    scaffold/sync ids already undone and undo ids already redone."""
    cmds = session.execute(
        select(CreativeCommand).where(
            CreativeCommand.project_id == project.id,
            CreativeCommand.status == "committed",
            CreativeCommand.command_type.in_(
                ["shotlist.scaffold", "shotlist.sync",
                 "shotlist.undo", "shotlist.redo"]),
        ).order_by(CreativeCommand.created_at.desc())
    ).scalars().all()
    undone: set[str] = set()
    redone: set[str] = set()
    for c in cmds:
        after = _shotlist_after(session, c)
        if c.command_type == "shotlist.undo" and after.get("undone_command_id"):
            undone.add(after["undone_command_id"])
        if c.command_type == "shotlist.redo" and after.get("redone_undo_id"):
            redone.add(after["redone_undo_id"])
    return cmds, undone, redone


def _shotlist_after(session: Session, cmd: CreativeCommand) -> dict:
    txn = session.execute(
        select(CommandTransaction).where(
            CommandTransaction.command_id == cmd.id)
    ).scalar_one_or_none()
    return ((txn.audit_json or {}).get("after") or {}) if txn else {}


def _shotlist_batch_of(session: Session, cmd: CreativeCommand) -> dict:
    batch = _shotlist_after(session, cmd).get("batch")
    if not batch:
        raise CommandError(409, "shot-list command has no recorded batch")
    return batch


def _commit_timeline(session: Session, project: Project, command: CreativeCommand,
                     command_type: str, payload: dict, audit: dict) -> None:
    """C5-A — timeline + clip mutations. Clip ops revalidate against the
    PINNED source geometry (src_frames captured at insert), never
    against the asset's current version."""
    from app.domain import timeline as tld

    def tl():
        return _get_timeline(session, project, payload)

    def _expect(t):
        """Stale-approval guard — preview emits resolved_timeline; a
        commit after any other timeline mutation refuses."""
        exp = payload.get("expected_timeline")
        if exp is not None and (
                exp.get("id") != t.id
                or exp.get("revision") != t.revision):
            raise CommandError(
                422, "timeline changed since preview — re-preview")

    try:
        if command_type == "timeline.create":
            t = tld.create_timeline(
                session, project.id, name=payload["name"],
                description=payload.get("description", ""),
                fps_num=payload.get("fps_num", 24),
                fps_den=payload.get("fps_den", 1),
                command_id=command.id)
            audit["after"]["timeline_id"] = t.id
            return
        t = tl()
        _expect(t)
        if command_type == "timeline.update":
            fields = {f: payload[f] for f in
                      ("name", "description", "fps_num", "fps_den")
                      if f in payload}
            before = tld.update_timeline(
                session, t, fields=fields, command_id=command.id,
                change_summary=payload.get("change_summary")
                or "Updated timeline")
            audit["before"]["snapshot"] = before
        elif command_type in ("timeline.archive", "timeline.unarchive"):
            before = tld.set_timeline_archived(
                session, t, archived=command_type == "timeline.archive",
                command_id=command.id)
            audit["before"]["status"] = before
        elif command_type == "timeline.duplicate":
            dup = tld.duplicate_timeline(
                session, t, name=payload.get("name"),
                command_id=command.id)
            audit["after"]["duplicated_timeline_id"] = dup.id
        elif command_type == "timeline.revert":
            try:
                tld.revert_timeline(
                    session, t, int(payload["to_revision"]),
                    command_id=command.id)
            except KeyError:
                raise CommandError(404, "revision not found") from None
            audit["after"]["reverted_to"] = int(payload["to_revision"])
        elif command_type in ("timeline.undo", "timeline.redo"):
            try:
                entry = (tld.undo_timeline(session, t, command_id=command.id)
                         if command_type == "timeline.undo"
                         else tld.redo_timeline(session, t, command_id=command.id))
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
            audit["after"][f"{command_type[9:]}ed_revision"] = entry["rev"]
        elif command_type in ("timeline.clip.insert",
                              "timeline.clip.place"):
            clip = tld.insert_clip(
                session, t, project_id=project.id,
                asset_id=payload["asset_id"],
                version_id=payload.get("version_id"),
                in_frame=payload.get("in_frame"),
                out_frame=payload.get("out_frame"),
                position=payload.get("position"),
                shot_id=payload.get("shot_id"),
                scene_id=payload.get("scene_id"),
                allow_duplicate=bool(payload.get("allow_duplicate")),
                track_id=payload.get("track_id"),
                start_frames=payload.get("start_frames"),
                ripple_scope=payload.get("ripple_scope"),
                command_id=command.id)
            audit["after"]["clip_id"] = clip.id
            audit["after"]["position"] = clip.position
            audit["after"]["track_id"] = clip.track_id
            audit["after"]["start_frames"] = clip.start_frames
        elif command_type == "timeline.clip.remove":
            try:
                clip = tld.get_clip(session, t, payload["clip_id"])
            except KeyError:
                raise CommandError(404, "clip not found on this timeline") from None
            tld.remove_clip(session, t, clip,
                            ripple_scope=payload.get("ripple_scope"),
                            command_id=command.id)
        elif command_type == "timeline.clip.move":
            try:
                clip = tld.get_clip(session, t, payload["clip_id"])
            except KeyError:
                raise CommandError(404, "clip not found on this timeline") from None
            tld.move_clip(session, t, clip,
                          to_index=payload.get("to_index"),
                          to_track_id=payload.get("to_track_id"),
                          start_frames=payload.get("start_frames"),
                          command_id=command.id)
        elif command_type == "timeline.clip.duplicate":
            try:
                clip = tld.get_clip(session, t, payload["clip_id"])
            except KeyError:
                raise CommandError(404, "clip not found on this timeline") from None
            try:
                dup = tld.duplicate_clip(session, t, clip,
                                         command_id=command.id)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
            audit["after"]["clip_id"] = dup.id
            audit["after"]["start_frames"] = dup.start_frames
        elif command_type == "timeline.track.add":
            tr = tld.add_track(
                session, t, kind=payload.get("kind", "video"),
                name=payload.get("name", ""), command_id=command.id)
            audit["after"]["track_id"] = tr.id
        elif command_type == "timeline.track.update":
            try:
                tr = tld.get_track(session, t, payload["track_id"])
            except KeyError:
                raise CommandError(
                    404, "track not found on this timeline") from None
            tld.update_track(
                session, t, tr,
                fields={f: payload[f] for f in
                        ("name", "visible", "locked", "muted",
                         "solo", "gain_db")
                        if f in payload},
                command_id=command.id)
        elif command_type == "timeline.track.reorder":
            try:
                tr = tld.get_track(session, t, payload["track_id"])
            except KeyError:
                raise CommandError(
                    404, "track not found on this timeline") from None
            tld.reorder_track(
                session, t, tr, to_position=payload["to_position"],
                command_id=command.id)
        elif command_type == "timeline.track.remove":
            try:
                tr = tld.get_track(session, t, payload["track_id"])
            except KeyError:
                raise CommandError(
                    404, "track not found on this timeline") from None
            tld.remove_track(session, t, tr, command_id=command.id)
        elif command_type == "timeline.track.automation":
            try:
                tr = tld.get_track(session, t, payload["track_id"])
            except KeyError:
                raise CommandError(
                    404, "track not found on this timeline") from None
            try:
                tld.set_track_automation(
                    session, t, tr, points=payload["points"],
                    interp=payload.get("interp"),
                    command_id=command.id)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        elif command_type == "timeline.clip.trim":
            try:
                clip = tld.get_clip(session, t, payload["clip_id"])
            except KeyError:
                raise CommandError(404, "clip not found on this timeline") from None
            tld.trim_clip(session, t, clip,
                          in_frame=payload.get("in_frame"),
                          out_frame=payload.get("out_frame"),
                          ripple_scope=payload.get("ripple_scope"),
                          command_id=command.id)
        elif command_type == "timeline.clip.gain":
            try:
                clip = tld.get_clip(session, t, payload["clip_id"])
            except KeyError:
                raise CommandError(404, "clip not found on this timeline") from None
            try:
                tld.set_clip_gain(session, t, clip,
                                  gain_db=payload.get("gain_db"),
                                  command_id=command.id)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        elif command_type in ("timeline.clip.fade",
                              "timeline.clip.automation"):
            try:
                clip = tld.get_clip(session, t, payload["clip_id"])
            except KeyError:
                raise CommandError(404, "clip not found on this timeline") from None
            try:
                if command_type == "timeline.clip.fade":
                    tld.set_clip_fades(
                        session, t, clip,
                        fields={f: payload[f] for f in (
                            "fade_in_units", "fade_in_curve",
                            "fade_out_units", "fade_out_curve")
                            if f in payload},
                        command_id=command.id)
                else:
                    tld.set_clip_automation(
                        session, t, clip, points=payload["points"],
                        interp=payload.get("interp"),
                        command_id=command.id)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        elif command_type == "timeline.crossfade.set":
            try:
                xf = tld.set_crossfade(
                    session, t, out_clip_id=payload["out_clip_id"],
                    in_clip_id=payload["in_clip_id"],
                    tl_start=payload.get("tl_start"),
                    tl_frames=payload.get("tl_frames"),
                    curve=payload.get("curve"),
                    command_id=command.id)
                audit["after"]["crossfade_id"] = xf.id
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        elif command_type == "timeline.crossfade.clear":
            try:
                tld.clear_crossfade(session, t,
                                    crossfade_id=payload["crossfade_id"],
                                    command_id=command.id)
            except tld.TimelineError as exc:
                raise CommandError(422, str(exc)) from exc
        elif command_type == "timeline.clip.split":
            try:
                clip = tld.get_clip(session, t, payload["clip_id"])
            except KeyError:
                raise CommandError(404, "clip not found on this timeline") from None
            right = tld.split_clip(
                session, t, clip, at_frame=payload["at_frame"],
                command_id=command.id)
            audit["after"]["right_clip_id"] = right.id
            audit["after"]["split_at_frame"] = payload["at_frame"]
        elif command_type == "timeline.gap.close":
            audit["after"]["closed_frames"] = tld.close_gap(
                session, t, track_id=payload["track_id"],
                at_frame=payload["at_frame"], command_id=command.id)
        elif command_type == "timeline.gap.insert":
            audit["after"]["shifted"] = tld.insert_gap(
                session, t, track_id=payload["track_id"],
                at_frame=payload["at_frame"], frames=payload["frames"],
                command_id=command.id)
        elif command_type in ANIM_COMMAND_TYPES:
            # I3 — one staged plan, one transactional write, ONE
            # coherent timeline revision per command (batch included).
            from app.domain import anim_store
            try:
                effects = anim_store.commit_ops(
                    session, t, _anim_ops_for(command_type, payload),
                    command_id=command.id,
                    summary=_summary(command_type, payload))
            except anim_store.AnimStoreError as exc:
                raise CommandError(422, str(exc)) from exc
            except KeyError:
                raise CommandError(
                    404, "clip not found on this timeline") from None
            audit["after"]["anim_ops"] = [
                {k: e[k] for k in (
                    "op", "clip_id", "channel_id", "param", "action",
                    "key_id", "resolved_frame", "displaced_key_id",
                    "family")
                 if k in e}
                for e in effects]
        elif command_type in TIMELINE_SPATIAL_COMMANDS:
            # AVEP-3-I1 — one staged plan, one transactional write,
            # ONE coherent timeline revision per command.
            from app.domain import spatial_store as _ss
            try:
                if command_type == "timeline.spatial.bind":
                    _plan = _plan_spatial(
                        session, project, command_type, payload)
                    row = _ss.bind_clip(
                        session, _plan["clip"], _plan["path"],
                        fields={k: payload[k] for k in (
                            "enabled", "mode", "direction",
                            "orientation", "orientation_offset_deg",
                            "time_domain", "static_progress")
                            if k in payload})
                    tld._touch(
                        session, t, command_id=command.id,
                        summary=_summary(command_type, payload))
                    effects = [{"op": "spatial.bind",
                                "clip_id": _plan["clip"].id,
                                "path_id": row.path_id,
                                "binding_id": row.id,
                                "enabled": row.enabled}]
                elif command_type == "timeline.spatial.unbind":
                    _plan = _plan_spatial(
                        session, project, command_type, payload)
                    _ss.unbind_clip(session, _plan["clip"])
                    tld._touch(
                        session, t, command_id=command.id,
                        summary=_summary(command_type, payload))
                    effects = [{"op": "spatial.unbind",
                                "clip_id": _plan["clip"].id}]
                else:
                    ops = payload.get("operations")
                    effects = _ss.commit_binding_ops(
                        session, t, str(payload.get("clip_id") or ""),
                        ops, command_id=command.id,
                        summary=_summary(command_type, payload))
            except _ss.SpatialStoreError as exc:
                raise CommandError(422, str(exc)) from exc
            except KeyError as exc:
                raise CommandError(
                    404, str(exc).strip("'")) from None
            audit["after"]["spatial_ops"] = [
                {k: e[k] for k in (
                    "op", "clip_id", "path_id", "binding_id", "action",
                    "key_id", "resolved_frame", "displaced_key_id")
                 if k in e}
                for e in effects]
        elif command_type in TIMELINE_COMPOSITE_COMMANDS:
            # AVEP-4-I5 — one staged plan, one transactional write,
            # ONE coherent timeline revision per command (the
            # TIMELINE_SPATIAL_COMMANDS precedent).
            from app.domain import composite_store as _comps
            try:
                _plan = _plan_composite(
                    session, project, command_type, payload)
                if command_type == "timeline.composite.set":
                    row = _comps.set_layer(
                        session, _plan["clip"],
                        fields={k: payload[k] for k in (
                            "enabled", "blend_mode", "locked")
                            if k in payload})
                    tld._touch(
                        session, t, command_id=command.id,
                        summary=_summary(command_type, payload))
                    effects = [{"op": "composite.set",
                                "clip_id": _plan["clip"].id,
                                "layer_id": row.id,
                                "enabled": row.enabled,
                                "blend_mode": row.blend_mode,
                                "locked": row.locked}]
                elif command_type == "timeline.composite.matte":
                    row = _comps.set_matte(
                        session, _plan["clip"],
                        {k: payload[k] for k in (
                            "mode", "source_clip_id") if k in payload})
                    tld._touch(
                        session, t, command_id=command.id,
                        summary=_summary(command_type, payload))
                    effects = [{"op": "composite.matte",
                                "clip_id": _plan["clip"].id,
                                "layer_id": row.id,
                                "mode": _comps._row_matte(row)
                                        .get("mode"),
                                "source_clip_id":
                                    _comps._row_matte(row)
                                    .get("source_clip_id")}]
                elif command_type == "timeline.composite.reset":
                    _comps.reset_layer(session, _plan["clip"])
                    tld._touch(
                        session, t, command_id=command.id,
                        summary=_summary(command_type, payload))
                    effects = [{"op": "composite.reset",
                                "clip_id": _plan["clip"].id}]
                else:
                    ops = payload.get("operations")
                    effects = _comps.commit_layer_ops(
                        session, t, str(payload.get("clip_id") or ""),
                        ops, command_id=command.id,
                        summary=_summary(command_type, payload))
            except _comps.CompositeStoreError as exc:
                raise CommandError(422, str(exc)) from exc
            except KeyError as exc:
                raise CommandError(
                    404, str(exc).strip("'")) from None
            audit["after"]["composite_ops"] = [
                {k: e[k] for k in (
                    "op", "clip_id", "layer_id", "action",
                    "mode", "source_clip_id", "blend_mode",
                    "enabled", "locked")
                 if k in e}
                for e in effects]
        elif command_type in TIMELINE_CAMERA_COMMANDS:
            # AVEP-3-I3 — one staged plan, one transactional write,
            # ONE coherent timeline revision per command (assignments
            # are timeline-scoped state riding the undo stack).
            from app.domain import camera_store as _cs
            try:
                _plan = _plan_camera_assign(
                    session, project, command_type, payload)
                if command_type == "timeline.camera.assign":
                    arow, replaced = _cs.assign_camera(
                        session, t, shot_id=_plan["shot_id"],
                        camera=_plan["camera"])
                    tld._touch(
                        session, t, command_id=command.id,
                        summary=_summary(command_type, payload))
                    effects = [{"op": "camera.assign",
                                "shot_id": _plan["shot_id"],
                                "camera_id": arow.camera_id,
                                "assignment_id": arow.id,
                                "replaced": replaced}]
                else:
                    _removed_cam = _plan["resolved"]["camera_id"]
                    _cs.unassign_camera(
                        session, t, shot_id=_plan["shot_id"])
                    tld._touch(
                        session, t, command_id=command.id,
                        summary=_summary(command_type, payload))
                    effects = [{"op": "camera.unassign",
                                "shot_id": _plan["shot_id"],
                                "camera_id": _removed_cam}]
            except _cs.CameraStoreError as exc:
                raise CommandError(422, str(exc)) from exc
            except KeyError as exc:
                raise CommandError(
                    404, str(exc).strip("'")) from None
            audit["after"]["camera_assign_ops"] = [
                {k: e[k] for k in (
                    "op", "shot_id", "camera_id", "assignment_id",
                    "replaced")
                 if k in e}
                for e in effects]
        audit["after"]["timeline_id"] = t.id
    except tld.TimelineError as exc:
        raise CommandError(422, str(exc)) from exc
    except KeyError as exc:
        raise CommandError(404, str(exc).strip("'")) from None


def _scene_cast_row(session: Session, scene_id: str, character_id: str):
    from app.db.models import SceneCharacter
    row = session.execute(
        select(SceneCharacter).where(
            SceneCharacter.scene_id == scene_id, SceneCharacter.character_id == character_id
        )
    ).scalar_one_or_none()
    if row is None:
        raise CommandError(404, "character is not in this scene's cast")
    return row


def _shot_cast_row(session: Session, shot_id: str, character_id: str):
    from app.db.models import ShotCharacter
    row = session.execute(
        select(ShotCharacter).where(
            ShotCharacter.shot_id == shot_id, ShotCharacter.character_id == character_id
        )
    ).scalar_one_or_none()
    if row is None:
        raise CommandError(404, "character is not in this shot's cast")
    return row


def _share_asset(session: Session, project: Project, asset_id: str, audit: dict) -> Asset:
    asset = session.get(Asset, asset_id)
    audit["before"]["scope"] = asset.scope
    asset.scope = "shared"
    audit["after"]["scope"] = "shared"
    audit["after"]["asset_id"] = asset.id
    return asset


def _link_asset(session: Session, project: Project, asset: Asset, mode: str, audit: dict) -> Asset:
    if mode == "copy":
        clone_asset = Asset(
            id=new_id(), project_id=project.id, name=asset.name, kind=asset.kind,
            origin="shared", scope="project", status=asset.status, uri=asset.uri,
            sha256=asset.sha256, byte_size=asset.byte_size,
            provenance_json={"copied_from": asset.id, "source_project_id": asset.project_id},
        )
        session.add(clone_asset)
        session.flush()
        from app.db.models import AssetVersion
        for v in session.execute(
            select(AssetVersion).where(AssetVersion.asset_id == asset.id)
        ).scalars():
            nv = AssetVersion(
                id=new_id(), asset_id=clone_asset.id, version_no=v.version_no,
                sha256=v.sha256, media_json=dict(v.media_json or {}),
            )
            session.add(nv)
            session.flush()
            if asset.current_version_id == v.id:
                clone_asset.current_version_id = nv.id
        link = SharedAssetLink(
            id=new_id(), project_id=project.id, asset_id=clone_asset.id,
            source_project_id=asset.project_id, mode="copy",
        )
        session.add(link)
        audit["after"]["asset_id"] = clone_asset.id
        return clone_asset
    link = session.execute(
        select(SharedAssetLink).where(
            SharedAssetLink.project_id == project.id, SharedAssetLink.asset_id == asset.id
        )
    ).scalar_one_or_none()
    if link is None:
        session.add(SharedAssetLink(
            id=new_id(), project_id=project.id, asset_id=asset.id,
            source_project_id=asset.project_id, mode="link",
        ))
    audit["after"]["asset_id"] = asset.id
    return asset


def commit(session: Session, project: Project, *, command_type: str, payload: dict,
           scope: str, origin: str, target_type: str | None, target_id: str | None,
           expected_revision: int, idempotency_key: str,
           job_engine=None, storage=None, vault=None,
           session_factory=None, data_dir=None,
           internal_execbind: bool = False,
           execbind_expected: dict | None = None) -> dict:
    if not internal_execbind:
        if execbind_expected is not None:
            raise CommandError(
                422, "execbind_expected requires internal_execbind — "
                     "a payload field cannot authorize it")
    elif command_type not in EXECBIND_COMMANDS:
        raise CommandError(
            422, f"internal_execbind does not apply to "
                 f"'{command_type}'")
    elif not _execbind_adapter_supported(
            _execbind_adapter(command_type)):
        # E1 — pinned execution covers standard subprocess adapters
        # only; the persistent command refuses on ITS command-mapped
        # adapter before any expected-binding handling. Other routing
        # paths (a local-adapter stamp on generate.image) are refused
        # where the effective adapter is resolved — _execbind_commit.
        _execbind_refuse_persistent(_execbind_adapter(command_type))
    elif execbind_expected is None:
        # C1 — trusted commit REQUIRES the approved binding produced by
        # a trusted preview; it never silently constructs a replacement
        # under a stale or absent expected contract.
        raise CommandError(
            422, "internal_execbind commit requires the approved "
                 "execbind_expected binding from a trusted preview — "
                 "refusing to silently construct a replacement")
    existing = session.execute(
        select(CreativeCommand).where(CreativeCommand.idempotency_key == idempotency_key)
    ).scalar_one_or_none()
    if existing:
        # Idempotent replay returns the recorded outcome and NEVER
        # re-runs the handler — but a reused key with a different
        # command type, project, or payload fails closed.
        same = (
            existing.command_type == command_type
            and existing.project_id == project.id
            and json.dumps(existing.payload_json, sort_keys=True,
                           default=str) == json.dumps(
                               payload, sort_keys=True, default=str))
        if not same:
            raise CommandError(
                409, "idempotency_key already committed with a "
                     "different payload — refusing to replay")
        # C4 — replay equivalence also covers the approved execution
        # identity: an identical public payload is not the whole
        # contract. pinned↔unpinned under one key, or a different
        # approved binding (installation, artifact, member evidence),
        # is a conflict — never a silent cross-mode or cross-
        # installation replay.
        prior_job = session.execute(
            select(GenerationJob).where(
                GenerationJob.idempotency_key ==
                f"job:{idempotency_key}")).scalar_one_or_none()
        prior_req = (prior_job.request_json
                     if prior_job is not None else {}) or {}
        if internal_execbind:
            if prior_req.get("binding_required") is None:
                raise CommandError(
                    409, "idempotency_key previously committed an "
                         "unpinned generation — refusing to replay "
                         "as pinned")
            approved = _execbind_commit(
                session, command_type, payload,
                expected=execbind_expected)
            if approved != prior_req.get("execution_binding"):
                raise CommandError(
                    409, "idempotency_key was committed with a "
                         "different approved execution binding — "
                         "refusing to replay")
        elif prior_req.get("binding_required") is not None:
            raise CommandError(
                409, "idempotency_key previously committed a pinned "
                     "generation — refusing to replay as unpinned")
        return {"command": existing, "idempotent_replay": True}

    if project.status == "archived" and command_type != "project.restore":
        raise CommandError(409, "project is archived; restore it before making changes")
    if expected_revision != project.revision:
        raise CommandError(409, f"revision conflict: expected {expected_revision}, current {project.revision}")

    # The hydrated project can be stale (the get_project dependency may
    # have read before a competing commit landed). Re-check against a
    # fresh, live read so the loser exits before writing anything into a
    # stale-snapshot transaction (which would surface as a 500 "database
    # is locked" on write-upgrade, not a clean 409).
    if session_factory is not None:
        with session_factory() as fresh:
            live_revision = fresh.execute(
                select(Project.revision).where(Project.id == project.id)
            ).scalar_one()
        if live_revision != expected_revision:
            raise CommandError(
                409, f"revision conflict: expected {expected_revision}, "
                     f"current {live_revision}")

    warnings = _validate(session, project, command_type, payload)
    before_revision = project.revision
    audit: dict[str, Any] = {"before": {}, "after": {}, "warnings": warnings}
    job: GenerationJob | None = None
    # B2a — validate_run must dispatch AFTER the command transaction
    # commits: the handler runs while this session holds the write lock,
    # and live dispatch books its own BEGIN IMMEDIATE transaction on a
    # separate session — dispatching here would deadlock on the same
    # database file.
    post_commit: Any | None = None
    # Full bridge payloads may be richer than the durable audit record —
    # e.g. watch.scan returns candidate paths to the live session while the
    # audit keeps only counts (data minimization).
    bridge_response: dict | None = None

    command = CreativeCommand(
        id=new_id(),
        project_id=project.id,
        origin=origin,
        command_type=command_type,
        scope=scope,
        target_type=target_type,
        target_id=target_id,
        payload_json=payload,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
        status="committed",
    )
    session.add(command)
    session.flush()

    parts = _entity_parts(command_type)
    if command_type == "prompt.set_text":
        draft = session.execute(
            select(PromptDraft).where(PromptDraft.project_id == project.id)
        ).scalar_one_or_none()
        if draft is None:
            draft = PromptDraft(id=new_id(), project_id=project.id, text="", scope=scope)
            session.add(draft)
            session.flush()
        audit["before"]["text"] = draft.text
        audit["after"]["text"] = payload.get("text", "")
        draft.text = payload.get("text", "")

    elif command_type == "project.rename":
        name = (payload.get("name") or "").strip()
        if not name:
            raise CommandError(422, "name is required")
        audit["before"]["name"] = project.name
        audit["after"]["name"] = name
        project.name = name

    elif command_type in {"project.archive", "project.restore"}:
        new_status = "archived" if command_type == "project.archive" else "active"
        audit["before"]["status"] = project.status
        audit["after"]["status"] = new_status
        project.status = new_status

    elif command_type == "project.update_settings":
        for f in PROJECT_SETTING_FIELDS:
            if f in payload:
                audit["before"][f] = getattr(project, f)
                setattr(project, f, payload[f])
                audit["after"][f] = payload[f]
        if "settings" in payload:
            audit["before"]["settings"] = project.settings_json
            merged = {**(project.settings_json or {}), **(payload["settings"] or {})}
            project.settings_json = merged
            audit["after"]["settings"] = merged

    elif command_type == "project.duplicate":
        new_name = (payload.get("name") or f"{project.name} (copy)").strip()
        clone = _duplicate_project(session, project, new_name, command)
        audit["after"]["duplicate_project_id"] = clone.id

    elif command_type == "project.delete":
        # Open spend reservations must be reconciled first: deleting
        # now would orphan the hold — it would keep counting against
        # global budgets forever with no reachable reconcile route
        # (financial rows deliberately outlive the project).
        open_holds = session.execute(
            select(func.count()).select_from(SpendReservation).where(
                SpendReservation.project_id == project.id,
                SpendReservation.status == "open")).scalar_one()
        if open_holds:
            raise CommandError(
                422, f"cannot delete: {open_holds} spend reservation(s) "
                     "still open — reconcile them (spend.reconcile) or "
                     "wait for the jobs to finish first")
        audit["before"]["name"] = project.name
        audit["before"]["status"] = project.status
        # P-3 — drop this project's proxy lifecycle rows BEFORE the
        # blob sweep: delete_row frees blobs no other reference holds
        # while blobs shared with other projects' proxy rows survive.
        # The rows would otherwise cascade and leak their blobs.
        from app.domain import proxy as pxd
        for _prow in session.execute(
                select(MediaProxy).where(
                    MediaProxy.project_id == project.id)).scalars().all():
            pxd.delete_row(session, storage, _prow)
        # AVEP-3-I1 — drop spatial bindings + paths BEFORE the cascade:
        # the bindings' RESTRICT path FK must not let cascade order
        # decide. Rows are timeline/entity state — no files involved.
        from app.db.models import SpatialBinding, SpatialPath
        session.execute(delete(SpatialBinding).where(
            SpatialBinding.project_id == project.id))
        session.execute(delete(SpatialPath).where(
            SpatialPath.project_id == project.id))
        # AVEP-3-I3 — same discipline for camera assignments + cameras
        # (the assignments' RESTRICT camera FK).
        from app.domain import camera_store as _cs
        _cs.delete_project_cameras(session, project.id)
        # AVEP-4-I1 — same discipline for tracks + observations (the
        # track's RESTRICT source-asset FK).
        from app.domain import tracking_store as _ts
        _ts.delete_project_tracks(session, project.id)
        # Hard delete: FK cascades remove child rows; blobs are immutable
        # and may still be referenced by duplicates/links — only
        # unreferenced files are unlinked.
        _delete_project_files(session, project.id)
        session.delete(project)
        session.add(AuditEvent(
            id=new_id(), project_id=None, event_type="project.deleted",
            payload_json={"project_id": project.id, "name": audit["before"]["name"],
                          "command_id": command.id},
        ))
        # Project row is gone — return early; no revision bump.
        return {"command": command, "job": None, "idempotent_replay": False,
                "warnings": warnings, "deleted": True}

    elif command_type == "asset.share":
        _share_asset(session, project, payload["asset_id"], audit)

    elif command_type in ("bridge.prepare", "bridge.launch"):
        from app.domain import bridge as _bridge
        provider = _bridge.get_provider(payload["provider_key"])
        strat, _err = _bridge.resolve_strategy(
            provider, command_type.rsplit(".", 1)[1],
            payload.get("strategy_id"))
        if command_type == "bridge.prepare":
            prepared, meta = _bridge.prepare_prompt(provider, strat, payload)
            audit["after"]["bridge"] = {
                "action": "prepare", **meta,
                "prepared_text": prepared, "char_count": len(prepared),
            }
        else:
            # Validate + audit only — the validated destination goes to the
            # client, which performs the shell.open after explicit user
            # interaction. The backend can never produce a browser window.
            url = _bridge.resolve_launch_url(provider, strat)
            audit["after"]["bridge"] = {
                "action": "launch", "provider_key": provider["key"],
                "strategy_id": strat["strategy_id"], "method": strat["method"],
                "url": url, "open_via": _bridge.OPEN_VIA,
            }

    elif command_type == "bridge.watch.scan":
        # Stage A ImportWatcher — audited read-only enumeration. Candidates
        # live only in the response; nothing is imported until a separate
        # bridge.import command confirms each file.
        import os
        from pathlib import Path
        from app.domain import bridge as _bridge
        from app.domain.providers import registry as _preg
        provider = _bridge.get_provider(payload["provider_key"])
        cfg = _preg.get_config(session).get(provider["key"], {})
        folder, _ferr = _bridge.validate_watch_folder(cfg)
        if folder is None:
            raise CommandError(422, _ferr)
        imported_norm: set[str] = set()
        for a in session.query(Asset).filter(
                Asset.project_id == project.id,
                Asset.origin == "external"):
            sp = ((a.provenance_json or {}).get("request") or {}) \
                .get("source_path")
            if sp:
                try:
                    imported_norm.add(
                        os.path.normcase(str(Path(sp).resolve(strict=False))))
                except OSError:
                    pass
        cands, truncated = _bridge.scan_watch_folder(
            folder, _bridge.watch_eligible_exts(provider), imported_norm)
        # Audit minimization: the durable record keeps only what answers
        # "a scan happened, how much did it find?" — full paths and the
        # candidate list go to the live response only, never to disk.
        audit["after"]["bridge"] = {
            "action": "watch_scan", "provider_key": provider["key"],
            "candidate_count": len(cands), "truncated": truncated,
            "folder_name": folder.name,
        }
        bridge_response = {
            "action": "watch_scan", "provider_key": provider["key"],
            "folder": str(folder), "candidates": cands,
            "truncated": truncated,
        }

    elif command_type in ("bridge.watch.enable", "bridge.watch.disable"):
        # Persisted opt-in/out — the flag lives in provider settings and is
        # re-read by the polling service every tick. Audited here as a
        # command; the command row IS the audit record (no path stored).
        from app.domain.providers import registry as _preg
        key = payload["provider_key"]
        cur = _preg.get_config(session).get(key, {})
        settings = dict(cur.get("settings") or {})
        enable = command_type.endswith("enable")
        settings["import_behavior"] = "poll" if enable else "manual"
        _preg.set_provider_config(session, key, {"settings": settings})
        audit["after"]["bridge"] = {
            "action": "watch_enable" if enable else "watch_disable",
            "provider_key": key,
        }
        bridge_response = dict(audit["after"]["bridge"])

    elif command_type == "bridge.cli.detect":
        # C1.5 §5 — read-only executable-path discovery. The binary is
        # never executed (no subprocess, no --version); a detected path is
        # unauthenticated and unverified. Paths go to the live response
        # only — the durable audit keeps status/counts, no filesystem data.
        from app.domain import bridge as _bridge
        from app.domain.cli_detect import detect_cli
        provider = _bridge.get_provider(payload["provider_key"])
        result = detect_cli(provider)
        audit["after"]["bridge"] = {
            "action": "cli_detect", "provider_key": provider["key"],
            "status": result["status"], "platform": result["platform"],
            "found_count": len(result["candidates"]),
            "skipped_untrusted": result["skipped_untrusted"],
        }
        bridge_response = {"action": "cli_detect", **result}

    elif command_type == "asset.link":
        asset = session.get(Asset, payload["asset_id"])
        _link_asset(session, project, asset, payload.get("mode", "link"), audit)

    elif (command_type not in ("shot.generate", "shot.video")
          and (command_type.startswith(
              ("scene.", "shot.", "entity.assets.", "refset."))
              or command_type == "character.duplicate")):
        _commit_storyboard(session, project, command, command_type, payload,
                           audit, storage=storage)

    elif command_type.startswith(("screenplay.", "screenplay_scene.",
                                  "shotlist.")):
        _commit_screenplay(session, project, command, command_type, payload,
                           audit)

    elif (command_type.startswith("keyframe.")
          # keyframe.generate enqueues a durable job — the JOB_COMMANDS
          # branch below must see it.
          and command_type != "keyframe.generate"):
        _commit_keyframe(session, project, command, command_type, payload,
                         audit)

    elif (command_type.startswith("clip.")
          # A4 — clip.generate enqueues a durable job; the JOB_COMMANDS
          # branch below must see it, not _commit_clip.
          and command_type != "clip.generate"):
        _commit_clip(session, project, command, command_type, payload,
                     audit)

    elif (command_type.startswith("dialogue.")
          # A5 — dialogue.generate enqueues a durable job; the
          # JOB_COMMANDS branch below must see it.
          and command_type != "dialogue.generate"):
        _commit_dialogue(session, project, command, command_type,
                         payload, audit)

    elif command_type == "cloud.plan":
        # A7 — durable approval record for a provider-neutral plan:
        # recomputes the plan and refuses when the pinned fingerprint
        # no longer matches (provider disabled, credential removed,
        # availability changed). Writes nothing else — the auditable
        # approval IS the commit.
        from app.domain import cloudplan as _cp
        resolved = _cp.resolved_plan(
            session, project,
            provider_key=payload["provider_key"],
            task=payload["task"],
            model_id=payload.get("model_id"),
            est_cost_usd=payload.get("est_cost_usd"),
            max_cost_usd=payload.get("max_cost_usd"),
            vault=vault, registry=getattr(
                job_engine, "_registry", None),
            adapter_for_command=lambda ct: _cloud_route_adapter(
                getattr(job_engine, "_registry", None), ct,
                payload.get("provider_key")))
        pinned = payload.get("expected_plan_fingerprint")
        if pinned is not None \
                and pinned != resolved.get("plan_fingerprint"):
            raise CommandError(
                422, {"error": "plan_stale",
                      "detail": "provider/capability/budget state changed "
                                "since the plan was previewed — re-preview"})
        if not resolved.get("would_admit"):
            raise CommandError(
                422, {"error": resolved.get("availability") or "refused",
                      "detail": resolved.get("unavailable_reason")
                      or "this plan would not be admitted"})
        audit["after"]["cloud_plan"] = resolved

    elif command_type.startswith("assembly."):
        _commit_assembly(session, project, command, command_type,
                         payload, audit)

    elif (command_type.startswith("timeline.")
          # C5-B — export enqueues a durable job; the JOB_COMMANDS
          # branch below must see it, not _commit_timeline. P-4 —
          # preview.render likewise; preview.clear is synchronous and
          # gets its own governed branch.
          and command_type not in ("timeline.export",
                                   "timeline.preview.render",
                                   "timeline.preview.clear")):
        _commit_timeline(session, project, command, command_type, payload,
                         audit)

    elif command_type == "timeline.preview.clear":
        # P-4 — governed deletion of rendered preview segments:
        # lifecycle rows + unreferenced CAS blobs only. Derived media
        # is never original content and never authoritative.
        if storage is None:
            raise CommandError(500, "storage unavailable")
        from app.domain import preview as pvd
        rows = _preview_segment_rows(session, project, payload)
        audit["before"]["preview_segments"] = [
            pvd.out_dict(r) for r in rows]
        deleted_ids = []
        for row in rows:
            deleted_ids.append(
                pvd.delete_row(session, storage, row)["deleted_row"])
        audit["after"]["preview_segments"] = []
        audit["deleted_preview_segment_ids"] = deleted_ids

    elif command_type.startswith("anim.preset."):
        _commit_anim_preset(session, project, command, command_type,
                            payload, audit)

    elif command_type.startswith("spatial.path."):
        _commit_spatial_path(session, project, command, command_type,
                             payload, audit)

    elif command_type.startswith("spatial.template."):
        _commit_spatial_template(session, project, command,
                                 command_type, payload, audit)

    elif command_type.startswith("camerafollow."):
        _commit_camerafollow(session, project, command, command_type,
                             payload, audit)

    elif command_type.startswith("trackcamera."):
        # AVEP-4-I3 — tracking-camera binding mutations are
        # synchronous spec/row writes inside the governed
        # transaction.
        _commit_trackcamera(session, project, command, command_type,
                            payload, audit)

    elif command_type.startswith("track.") and command_type not in (
            "track.run", "track.retrack"):
        # AVEP-4-I1 — track.run/retrack enqueue durable jobs (the
        # JOB_COMMANDS branch owns them); everything else mutates
        # synchronously inside this transaction.
        _commit_track(session, project, command, command_type,
                      payload, audit)

    elif command_type.startswith("mask."):
        # AVEP-4-I2 — mask mutations are synchronous doc/row writes
        # inside the governed transaction.
        _commit_mask(session, project, command, command_type,
                     payload, audit)

    elif command_type.startswith("camera."):
        _commit_camera(session, project, command, command_type,
                       payload, audit)

    elif command_type == "asset.proxy.delete":
        # P-3 — governed deletion of derived proxies: lifecycle rows +
        # unreferenced CAS blobs only. Original media is referenced by
        # asset_versions and can never be removed by this path.
        if storage is None:
            raise CommandError(500, "storage unavailable")
        from app.domain import proxy as pxd
        rows = _proxy_delete_rows(session, project, payload)
        audit["before"]["proxies"] = [pxd.out_dict(r) for r in rows]
        deleted_ids = []
        for row in rows:
            deleted_ids.append(
                pxd.delete_row(session, storage, row)["deleted_row"])
        audit["after"]["proxies"] = []
        audit["deleted_proxy_ids"] = deleted_ids

    elif parts:
        _commit_entity(session, project, command, parts[0], parts[1], payload, audit)

    elif command_type in JOB_COMMANDS:
        if job_engine is None:
            raise CommandError(500, "job engine unavailable")
        request = _job_request(session, project, command_type, payload,
                               storage=storage)
        # C2.0c — provider-key routing for cloud text; all other
        # command types keep their JOB_COMMANDS mapping.
        _adapter_id = (_cloud_adapter_id(job_engine._registry,
                                         payload["provider_key"])
                       if command_type == "generate.text.cloud"
                       # G2-A — an explicit local target dispatches the
                       # real adapter compose stamped in the request.
                       else (request.get("local_adapter_id")
                             if request.get("execution_target") == "local"
                             # C4-B — the composed request decides which
                             # simulated image adapter runs (img2img when
                             # a source bound, else cloud text-to-image).
                             else ("cloud.image.img2img.sim"
                                   if command_type == "shot.generate"
                                   and request.get("mode") == "img2img"
                                   else JOB_COMMANDS[command_type])))
        # G2-A — fail closed: 'local' can only resolve to a real local
        # adapter stamped by the server-side compose AND registered in
        # this build. Anything else — missing stamp, foreign adapter id,
        # persistent inference disabled — refuses rather than falling
        # back to mock/simulated generation.
        if request.get("execution_target") == "local":
            if _adapter_id not in ("gen.image.sdcpp",
                                   "gen.image.sdcpp-server"):
                raise CommandError(
                    422, "local execution_target requires a resolvable "
                         "local adapter — refusing rather than falling "
                         "back to simulated generation")
            if job_engine._registry.get(_adapter_id) is None:
                raise CommandError(
                    422, f"local adapter '{_adapter_id}' is not available "
                         "in this build — persistent inference may be "
                         "disabled; select local_adapter 'sdcpp' or "
                         "enable it")
        # G2-B — loras only ever run on the subprocess adapter; any other
        # resolution (sim, server, video) refuses rather than dropping
        # the adapters or silently switching.
        if request.get("loras") and _adapter_id != "gen.image.sdcpp":
            raise CommandError(
                422, "LoRA adapters run on the 'gen.image.sdcpp' "
                     "subprocess adapter only")
        # A7 — a submit carrying plan_fingerprint pins the exact cloud
        # plan it was approved against; provider/credential/budget
        # drift since the preview refuses the submit.
        if payload.get("plan_fingerprint") is not None:
            from app.domain import cloudplan as _cp
            # Same task namespace the approval used — invert
            # TASK_ROUTES so a submit reproduces its plan's fingerprint.
            _COMMAND_TASK = {v: k for k, v in _cp.TASK_ROUTES.items()}
            _task = payload.get("task") or _COMMAND_TASK.get(
                command_type) or command_type
            _res = _cp.resolved_plan(
                session, project,
                provider_key=payload.get("provider_key"),
                task=_task,
                # Payload fields only — the approved plan fingerprints
                # what the user previewed, not the enriched request.
                model_id=payload.get("model_id"),
                est_cost_usd=payload.get("est_cost_usd"),
                max_cost_usd=payload.get("max_cost_usd"),
                vault=vault, registry=job_engine._registry,
                adapter_for_command=lambda ct: _cloud_route_adapter(
                    job_engine._registry, ct,
                    payload.get("provider_key")
                    or request.get("provider_key")))
            if _res.get("plan_fingerprint") != payload["plan_fingerprint"]:
                raise CommandError(
                    422, {"error": "plan_stale",
                          "detail": "provider, capability, credential, or "
                                    "budget state changed since the plan "
                                    "was approved — re-run cloud.plan"})
            # A matching fingerprint means the plan is unchanged — but a
            # pinned fingerprint of a plan that never admitted (e.g.
            # needs_key, over budget, unrouted) must still refuse here;
            # approval of a non-admitting plan is not authorization.
            if not _res.get("would_admit"):
                raise CommandError(
                    422, {"error": _res.get("availability") or "refused",
                          "detail": _res.get("unavailable_reason")
                                    or "the pinned plan would not admit "
                                       "this submit — re-run cloud.plan"})
        if internal_execbind:
            # U-5d-0 — trusted-internal commit stamps the complete
            # server-side binding into the durable request; the worker
            # fails closed if it is missing/malformed. Resolved against
            # the ACTUAL dispatched adapter so a local persistent-server
            # override still binds correctly.
            from app.domain import model_files
            request["binding_required"] = model_files.EXECBIND_VERSION
            request["execution_binding"] = _execbind_commit(
                session, command_type, payload,
                expected=execbind_expected, adapter_id=_adapter_id)
        try:
            job = job_engine.enqueue(
                session,
                project_id=project.id,
                adapter_id=_adapter_id,
                kind=_job_kind(command_type),
                request=request,
                idempotency_key=f"job:{idempotency_key}",
                command_id=command.id,
                model_key=payload.get("model_key"),
                # Generation has no mid-flight checkpoints — an interrupted
                # gen job restarts from scratch (bounded, user-initiated).
                resumable=command_type not in (
                    "generate.image", "generate.image.persistent",
                    "generate.video", "shot.video", "keyframe.generate",
                    "clip.generate", "dialogue.generate",
                    # Remote-scoped jobs reconcile, never auto-resubmit —
                    # a resubmit could duplicate (simulated) billable work.
                    "generate.text.cloud", "generate.image.cloud",
                    "generate.image.img2img", "generate.image.edit",
                    "sim.gpu.work",
                    # C5-B — an interrupted export restarts from
                    # scratch; never mid-file.
                    "timeline.export"),
            )
        except Exception as exc:
            from app.domain.jobs import OpBusyError
            # A bridge clipboard tempfile must not survive a failed enqueue —
            # it belongs to this workflow and is never a user file.
            from app.domain import bridge as _b
            if request.get("delete_source_after") and \
                    _b.is_bridge_tmp(request.get("source_path") or ""):
                from pathlib import Path as _P
                _P(request["source_path"]).unlink(missing_ok=True)
            if isinstance(exc, OpBusyError):
                raise CommandError(409, str(exc)) from exc
            raise
        audit["after"]["job_id"] = job.id
        if command_type == "keyframe.generate":
            # Durable link — the keyframe's current producing job;
            # history stays in generation_jobs.
            from app.db.models import Keyframe as _Kf
            _k = session.get(_Kf, payload.get("keyframe_id") or "")
            if _k is not None and _k.project_id == project.id:
                from app.domain import keyframes as _kd
                _k.generate_job_id = job.id
                _k.revision += 1
                _k.updated_at = utcnow()
                _kd.write_keyframe_revision(
                    session, _k, command_id=command.id,
                    summary="Generation enqueued")
                # The result pin this job's apply_command must match:
                # the revision AFTER this commit's bump. Any later edit,
                # archive, or newer generate leaves it stale → refused.
                req = dict(job.request_json or {})
                req["expected_result_revision"] = _k.revision
                job.request_json = req
                audit["after"]["keyframe_id"] = _k.id
        if command_type == "clip.generate":
            # A4 — same durable link + result pin as keyframes.
            from app.db.models import MotionClip as _Mc
            _c = session.get(_Mc, payload.get("clip_id") or "")
            if _c is not None and _c.project_id == project.id:
                from app.domain import motion_clips as _mc
                _c.generate_job_id = job.id
                _c.revision += 1
                _c.updated_at = utcnow()
                _mc.write_clip_revision(
                    session, _c, command_id=command.id,
                    summary="Generation enqueued")
                req = dict(job.request_json or {})
                req["expected_result_revision"] = _c.revision
                # A4-F2 — pin the source keyframes' exact publish state.
                # A mid-flight keyframe edit or a landing keyframe result
                # changes the source imagery this generation was approved
                # against; clip.result refuses without a fresh preview.
                req["expected_sources"] = _mc.sources_fingerprint(
                    session, _c)
                job.request_json = req
                audit["after"]["clip_id"] = _c.id
        if command_type == "dialogue.generate":
            # A5 — same durable link + result pins as keyframes/clips:
            # the revision AFTER this commit's bump plus the exact
            # speaker/element/scene publish state the generation was
            # approved against.
            from app.db.models import DialogueSegment as _Ds
            _d = session.get(_Ds, payload.get("segment_id") or "")
            if _d is not None and _d.project_id == project.id:
                from app.domain import dialogue as _dlg
                _d.generate_job_id = job.id
                _d.revision += 1
                _d.updated_at = utcnow()
                _dlg.write_segment_revision(
                    session, _d, command_id=command.id,
                    summary="Generation enqueued")
                req = dict(job.request_json or {})
                req["expected_result_revision"] = _d.revision
                req["expected_sources"] = _dlg.sources_fingerprint(
                    session, _d)
                req["expected_dialogue"] = _dialogue_fingerprint(_d)
                job.request_json = req
                audit["after"]["segment_id"] = _d.id
        if command_type in ("generate.text.cloud", "generate.image.cloud",
                            "generate.image.img2img", "generate.image.edit"):
            # Minimized durable record — the prompt body lives in the job
            # request (like local generation), never re-echoed to audit.
            audit["after"]["cloud"] = {
                "provider_key": payload.get("provider_key"),
                "model_id": request.get("model_id"),
                "execution_target": "cloud",
                "est_cost_usd": request.get("est_cost_usd"),
                "is_estimate": True, "simulated": True,
            }
            # C2.0b — budget gate + open reservation in THIS transaction:
            # admission, reservation insert and job enqueue are atomic.
            # Environment is derived from the trusted adapter/runtime,
            # never from client input: adapters that can state their
            # transport truth (cloud.text.rest — all-mocked transports)
            # report it; otherwise adapter_kind decides (mock → simulated).
            from app.domain import spend as _spend
            adapter = job_engine._registry.get(_adapter_id)
            env = getattr(adapter, "spend_environment", None) or (
                "simulated" if adapter is not None
                and adapter.profile.adapter_kind == "mock" else "live")
            if env == "live":
                # Independent execution boundary: even a future adapter
                # reporting a live transport must pass the complete
                # policy gate (opt-in + model grant + credential +
                # evidence freshness) before financial booking. No
                # stored state, env var, config, or payload can skip it.
                from app.domain import live_gate as _lg
                if vault is None:
                    raise CommandError(500, "credential vault unavailable")
                allowed, code = _lg.dispatch_admission(
                    session, provider_key=request["provider_key"],
                    model_id=request.get("model_id") or "",
                    max_cost_usd=payload.get("max_cost_usd"), vault=vault)
                if not allowed:
                    raise CommandError(422, {
                        "error": code,
                        "detail": "live dispatch admission refused"})
            try:
                res = _spend.admit(
                    session, job_id=job.id, command_id=command.id,
                    project_id=project.id,
                    provider_key=request["provider_key"], environment=env,
                    est_usd=request.get("est_cost_usd"),
                    max_usd=payload.get("max_cost_usd"),
                    app_state=getattr(job_engine, "_app_state", None))
            except _spend.BudgetError as exc:
                raise CommandError(422, exc.detail) from exc
            audit["after"]["cloud"]["reservation_id"] = res.id
            audit["after"]["cloud"]["reserved_micro"] = res.reserved_micro
            audit["after"]["cloud"]["environment"] = env
        if command_type == "bridge.import":
            audit["after"]["bridge"] = {
                "action": "import", "job_id": job.id,
                "provider_key": payload.get("provider_key"),
                "external_source": request.get("external_source"),
            }

    elif command_type in ("spend.budget_set", "spend.budget_remove",
                          "spend.reconcile"):
        # C2.0b — budget config and explicit reconciliation go through
        # the same preview→commit→audit path. Amounts in audit are
        # micro-USD integers; nothing sensitive is stored.
        from app.domain import spend as _spend
        target = payload.get("target", "project")
        if command_type == "spend.reconcile":
            try:
                outcome = _spend.reconcile(
                    session, project_id=project.id,
                    job_id=payload["job_id"], outcome=payload["outcome"],
                    actual_usd=payload.get("actual_usd"),
                    accept_overage=bool(payload.get("accept_overage")),
                    note=payload.get("note"))
            except _spend.BudgetError as exc:
                raise CommandError(422, exc.detail) from exc
            audit["after"]["reconcile"] = {
                "job_id": outcome["job_id"], "outcome": payload["outcome"],
                "status": outcome["status"],
                "environment": outcome.get("environment"),
            }
        else:
            if target not in ("project", "global"):
                raise CommandError(422, "target must be 'project' or 'global'")
            budget_pid = project.id if target == "project" else None
            if command_type == "spend.budget_set":
                row, old = _spend.set_budget(
                    session, project_id=budget_pid,
                    scope=payload.get("scope", ""),
                    limit_usd=payload.get("limit_usd"),
                    label=payload.get("label", ""))
                audit["before"]["budget"] = {
                    "limit_micro": old, "scope": row.scope,
                    "target": target}
                audit["after"]["budget"] = {
                    "limit_micro": row.limit_micro, "scope": row.scope,
                    "target": target}
                if old is not None and row.limit_micro < old:
                    audit["warnings"].append(
                        "Budget lowered — existing open reservations are "
                        "unchanged; new admissions refuse until "
                        "consumption drops below the new limit")
            else:
                row = _spend.remove_budget(
                    session, project_id=budget_pid,
                    scope=payload.get("scope", ""))
                if row is None:
                    raise CommandError(404, "no such budget")
                audit["before"]["budget"] = {
                    "limit_micro": row.limit_micro, "scope": row.scope,
                    "target": target}
                audit["after"]["budget"] = None
                audit["warnings"].append(
                    "Budget removed — that scope is now unconstrained")

    elif command_type in ("cloud.live.validate_arm",
                          "cloud.live.validate_run",
                          "cloud.live.validate_disarm"):
        # B2a — handled by the dedicated permit branch further down;
        # checked before the startswith branch so validate_* never
        # falls into the Stage A handler.
        from app.domain import live_permit as _lp
        from app.domain.workers.live_transport import LiveDispatchRefused
        if vault is None:
            raise CommandError(500, "credential vault unavailable")
        try:
            if command_type == "cloud.live.validate_arm":
                permit = _lp.arm(
                    session, project_id=project.id,
                    credential_ref=payload["credential_ref"],
                    prompt=payload["prompt"],
                    max_output_tokens=payload["max_output_tokens"],
                    max_cost_usd=payload["max_cost_usd"],
                    command_id=command.id, vault=vault,
                    data_dir=data_dir)
                # Prompt content stays in the job request only — the
                # audit records its length, never its body.
                audit["after"]["permit"] = {
                    "permit_id": permit["permit_id"],
                    "provider_key": permit["provider_key"],
                    "model_id": permit["model_id"],
                    "credential_ref": permit["credential_ref"],
                    "max_output_tokens": permit["max_output_tokens"],
                    "max_cost_usd": permit["max_cost_usd"],
                    "prompt_len": len(permit["prompt"]),
                    "request_fingerprint": permit.get(
                        "request_fingerprint"),
                    "stage": "B2a",
                }
            elif command_type == "cloud.live.validate_run":
                if session_factory is None:
                    raise CommandError(500, "session factory unavailable")
                job_id = new_id()
                # Durable job row created INSIDE this transaction —
                # the command commit and the job's 'validating' record
                # are atomic. A crash after commit leaves an auditable
                # accepted-but-never-dispatched state; the dispatch
                # itself transitions validating → dispatching →
                # succeeded|failed|unknown on its own session.
                session.add(GenerationJob(
                    id=job_id, project_id=project.id,
                    adapter_id="cloud.live.validate", kind="text",
                    idempotency_key=f"job:{idempotency_key}",
                    request_json={"stage": "B2a",
                                  "provider_key": _lp.PERMIT_PROVIDER,
                                  "model_id": _lp.PERMIT_MODEL},
                    status="validating", resumable=False,
                    execution_scope="remote",
                    command_id=command.id))
                session.flush()
                post_commit = (lambda: _lp.run_validation(
                    session_factory, project_id=project.id,
                    job_id=job_id,
                    job_idempotency_key=f"job:{idempotency_key}",
                    command_id=command.id, vault=vault,
                    data_dir=data_dir))
                audit["after"]["validate_run"] = {
                    "job_id": job_id,
                    "status": "dispatch_requested",
                    "stage": "B2a",
                }
            else:  # cloud.live.validate_disarm
                rec = _lp.disarm(
                    session, permit_id=str(payload["permit_id"]),
                    fingerprint=str(payload["permit_fingerprint"]),
                    reason=payload.get("reason"),
                    command_id=command.id)
                # Evidence only — id, fingerprint, timestamps, reason.
                # The prompt the permit carried stays in state, never
                # in audit.
                audit["after"]["disarm"] = {
                    "permit_id": rec["permit_id"],
                    # The fingerprint disarm verified against the armed
                    # record — IS the original armed permit's identity.
                    "permit_fingerprint": str(
                        payload["permit_fingerprint"]),
                    "voided_at": rec.get("voided_at"),
                    "replay": bool(rec.get("replay")),
                    "reason": rec.get("voided_reason"),
                }
        except (_lp.PermitRefused, LiveDispatchRefused) as exc:
            raise CommandError(
                422, {"error": exc.code,
                      "detail": str(exc)[:300]}) from exc

    elif command_type.startswith("cloud.live."):
        # C2 exit gate Stage A — durable enablement state only. These
        # commands never dispatch, never touch a transport, and never
        # read secret material (vault.status() metadata only).
        from app.domain import live_gate as _lg
        if vault is None:
            raise CommandError(500, "credential vault unavailable")
        try:
            if command_type == "cloud.live.enable":
                entry = _lg.enable(
                    session, provider_key=payload["provider_key"],
                    model_id=payload["model_id"],
                    credential_ref=payload["credential_ref"], vault=vault)
            elif command_type == "cloud.live.disable":
                entry = _lg.disable(
                    session, provider_key=payload["provider_key"],
                    reason=str(payload.get("reason") or "user"))
            elif command_type == "cloud.live.disable_all":
                _lg.disable_all(
                    session, reason=str(payload.get("reason") or "kill_switch"))
                entry = {"global_disabled": True}
            else:  # cloud.live.resume
                _lg.resume_global(session)
                entry = {"global_disabled": False}
        except _lg.LiveGateRefused as exc:
            raise CommandError(
                422, {"error": exc.code, "detail": str(exc)}) from exc
        audit["after"]["live"] = {
            "action": command_type.rsplit(".", 1)[1],
            "provider_key": payload.get("provider_key"),
            "model_id": payload.get("model_id"),
            "credential_ref": payload.get("credential_ref"),
            "stage": "A",
        }

    else:
        raise CommandError(422, f"unsupported command_type '{command_type}'")

    # Atomic optimistic-concurrency enforcement: the revision bump is a
    # guarded UPDATE, not a blind ORM writeback. `project` was hydrated by
    # the request dependency and can be stale — two competing commands may
    # both pass the Python check above on the same expected revision. The
    # WHERE clause makes the database the arbiter: exactly one writer can
    # advance `revision` from `before_revision`; the loser gets 0 rows and
    # this transaction rolls back (no duplicate revision rows, no partial
    # mutations, no post_commit job dispatch).
    bumped = session.execute(
        update(Project)
        .where(Project.id == project.id, Project.revision == before_revision)
        .values(revision=before_revision + 1)
    ).rowcount
    if bumped != 1:
        current = session.execute(
            select(Project.revision).where(Project.id == project.id)
        ).scalar_one()
        raise CommandError(
            409, f"revision conflict: expected {expected_revision}, "
                 f"current {current}")
    project.revision = before_revision + 1
    session.add(
        ProjectRevision(
            id=new_id(), project_id=project.id, revision=project.revision,
            command_id=command.id, summary=_summary(command_type, payload),
        )
    )
    session.add(
        CommandTransaction(
            id=new_id(), command_id=command.id, project_id=project.id,
            before_revision=before_revision, after_revision=project.revision,
            status="applied", audit_json=audit,
        )
    )
    session.add(
        AuditEvent(
            id=new_id(), project_id=project.id, event_type="command.committed",
            payload_json={"command_id": command.id, "command_type": command_type,
                          "job_id": job.id if job else None},
        )
    )
    out: dict[str, Any] = {
        "command": command, "job": job, "idempotent_replay": False, "warnings": warnings,
        "post_commit": post_commit,
    }
    if command_type == "project.duplicate":
        out["duplicate_project_id"] = audit["after"].get("duplicate_project_id")
    if command_type.startswith("bridge."):
        out["bridge"] = bridge_response or audit["after"].get("bridge")
    return out


def _proxy_delete_rows(session: Session, project: Project,
                       payload: dict) -> list[MediaProxy]:
    """Resolve the proxies a delete command targets — one row by id, or
    every proxy row of one asset. Scoped to this project, always."""
    pid = payload.get("proxy_id")
    if pid:
        row = session.get(MediaProxy, pid)
        if row is None or row.project_id != project.id:
            raise CommandError(404, "proxy not found in this project")
        return [row]
    aid = payload.get("asset_id")
    if not aid:
        raise CommandError(422, "proxy_id or asset_id is required")
    rows = session.execute(
        select(MediaProxy).where(
            MediaProxy.project_id == project.id,
            MediaProxy.source_asset_id == aid)).scalars().all()
    if not rows:
        raise CommandError(404, "no proxies recorded for this asset")
    return list(rows)


def _preview_segment_rows(session: Session, project: Project,
                          payload: dict) -> list:
    """Resolve the preview segments a clear command targets — one row
    by id, or every segment row of one timeline. Project-scoped."""
    from app.db.models import PreviewSegment
    tid = payload.get("timeline_id")
    sid = payload.get("segment_id")
    if sid:
        row = session.get(PreviewSegment, sid)
        if row is None or row.project_id != project.id:
            raise CommandError(
                404, "preview segment not found in this project")
        if tid and row.timeline_id != tid:
            raise CommandError(
                422, "segment_id does not belong to this timeline")
        return [row]
    if not tid:
        raise CommandError(422, "timeline_id is required")
    rows = session.execute(
        select(PreviewSegment).where(
            PreviewSegment.project_id == project.id,
            PreviewSegment.timeline_id == tid)).scalars().all()
    if not rows:
        raise CommandError(404, "no preview segments recorded for "
                                "this timeline")
    return list(rows)


def _job_kind(command_type: str) -> str:
    return {
        "sim.gpu.work": "sim",
        "generate.image.mock": "image",
        "generate.image": "image",
        "generate.image.persistent": "image",
        "generate.video": "video",
        "generate.text.cloud": "text",
        "generate.image.cloud": "image",
        "generate.image.img2img": "image",
        "generate.image.edit": "image",
        "shot.generate": "image",
        "shot.video": "video",
        "keyframe.generate": "image",
        "clip.generate": "video",
        "dialogue.generate": "audio",
        "asset.import": "import",
        "bridge.import": "import",
        "asset.relink": "relink",
        "assets.verify": "verify",
        "asset.waveform": "waveform",
        "asset.proxy.generate": "proxy",
        "backup.export": "backup",
        "backup.import": "import",
        "backup.restore": "restore",
        "timeline.export": "export",
        "timeline.preview.render": "preview",
        "track.run": "track",
        "track.retrack": "track",
    }[command_type]


def _cloud_adapter_id(registry, provider_key: str) -> str:
    """Route cloud text jobs by provider: documented REST contract
    impls (REST_PROVIDER_KEYS) run through cloud.text.rest; every
    other catalog provider keeps the in-memory mock contract."""
    rest = registry.get("cloud.text.rest")
    if rest is not None and getattr(rest, "supports_provider",
                                   lambda k: False)(provider_key):
        return "cloud.text.rest"
    return JOB_COMMANDS["generate.text.cloud"]


def _cloud_route_adapter(registry, command_type: str,
                         provider_key: str | None):
    """The adapter a cloud submit for (command, provider) would run —
    mirrors the JOB_COMMANDS + _cloud_adapter_id resolution at commit
    so cloud.plan reports the environment of the same adapter the
    dispatch path would pick."""
    if registry is None or not command_type:
        return None
    if command_type == "generate.text.cloud":
        return registry.get(_cloud_adapter_id(registry,
                                              provider_key or ""))
    return registry.get(JOB_COMMANDS.get(command_type))


def _export_edl(session: Session, tl) -> dict:
    """The EDL document an export will actually consume: `ade-edl/1`
    when the layout is v1-representable, else `ade-edl/2` (N1-D
    multitrack compositing). Preview and commit MUST agree via this."""
    from app.domain import timeline as tld
    from app.domain import spatial_store as _ss
    # AVEP-3-I1 — ade-edl/1 does not express spatial state; a clip
    # carrying a committed ENABLED binding routes to the v2 document
    # (which carries it — the I5 render reads it there). A disabled
    # binding is inert — it stays on v1, legacy neutral.
    for c in tld.list_clips(session, tl.id):
        row = _ss._binding_row(session, c.id)
        if row is not None and row.enabled:
            return tld.edl_json_v2(session, tl)
    # AVEP-3-I3 — ade-edl/1 does not express camera state either; a
    # committed ENABLED camera resolution routes to v2 where the
    # I5 render program evaluates it. Disabled/absent is neutral → v1.
    from app.domain import camera_store as _cs
    for c in tld.list_clips(session, tl.id):
        cam = (_cs.clip_camera(session, tl, c).get("camera")) or {}
        if cam.get("enabled"):
            return tld.edl_json_v2(session, tl)
    # AVEP-4-I2 — ade-edl/1 does not express mask state; a clip
    # carrying an ENABLED mask routes to v2 (maskstack/v1 + pinned
    # binding docs). Disabled/absent stacks stay neutral → v1.
    from app.domain import mask_store as _msx
    for c in tld.list_clips(session, tl.id):
        if any(r.enabled for r in _msx.stack_rows(session, c.id)):
            return tld.edl_json_v2(session, tl)
    try:
        return tld.edl_json(session, tl)
    except tld.TimelineError:
        return tld.edl_json_v2(session, tl)


def _edl_sha(session: Session, tl) -> str:
    """Deterministic hash of the canonical EDL document."""
    import hashlib
    return hashlib.sha256(json.dumps(
        _export_edl(session, tl),
        sort_keys=True).encode()).hexdigest()


def _job_request(session: Session, project: Project, command_type: str,
                 payload: dict, storage=None) -> dict:
    req: dict[str, Any] = {"command_type": command_type, **payload}
    if command_type == "timeline.export":
        # C5-B — the request embeds the pinned EDL (timeline revision +
        # EDL hash rechecked here, execution-time, not at preview).
        from app.domain import timeline as tld
        from app.domain import timeline_export as tx
        tl = _get_timeline(session, project, payload)
        exp = payload.get("expected_timeline")
        if exp is not None and (
                exp.get("id") != tl.id
                or exp.get("revision") != tl.revision):
            raise CommandError(
                422, "timeline changed since preview — re-preview")
        try:
            # N1-D — v1 document when the layout is representable,
            # else the full-fidelity v2 doc (never a silent flatten;
            # the chosen doc's sha is pinned below).
            edl = _export_edl(session, tl)
            edl_sha = _edl_sha(session, tl)
        except tld.TimelineError as exc:
            raise CommandError(422, str(exc)) from exc
        exp_sha = payload.get("expected_edl_sha")
        if exp_sha is not None and exp_sha != edl_sha:
            raise CommandError(
                422, "timeline edit-decision list changed since preview"
                     " — re-preview")
        profile = payload.get("profile", "source")
        req.update({
            "timeline_id": tl.id,
            "timeline_revision": tl.revision,
            "timeline_name": tl.name,
            "edl": edl,
            "edl_sha256": edl_sha,
            "profile": profile,
            "crf": payload.get("crf", tx.CRF_DEFAULT),
            "est_output_bytes": tx.est_output_bytes(edl, profile),
        })
        return req
    if command_type == "timeline.preview.render":
        # P-4 — the versioned contract + derivation fingerprint are
        # composed at commit against the pinned EDL (execution truth),
        # never echoed from the preview payload.
        from app.domain import timeline as tld
        from app.domain import timeline_export as tx
        from app.domain import preview as pvd
        from app.domain.media import binaries, supervise
        tl = _get_timeline(session, project, payload)
        exp = payload.get("expected_timeline")
        if exp is not None and (
                exp.get("id") != tl.id
                or exp.get("revision") != tl.revision):
            raise CommandError(
                422, "timeline changed since preview — re-preview")
        try:
            # P-4 — the canonical render document is always ade-edl/2
            # (the i5render/v1 composite path's input); its sha is the
            # segment's staleness identity.
            edl = pvd.edl_for(session, tl)
            edl_sha = pvd.edl_sha(session, tl)
        except tld.TimelineError as exc:
            raise CommandError(422, str(exc)) from exc
        exp_sha = payload.get("expected_edl_sha")
        if exp_sha is not None and exp_sha != edl_sha:
            raise CommandError(
                422, "timeline edit-decision list changed since preview"
                     " — re-preview")
        start = int(payload["start_frame"])
        end = int(payload["end_frame"])
        profile = payload.get("profile") or pvd.DEFAULT_PROFILE
        reasons = pvd.admission(edl, start, end)
        if reasons:
            raise CommandError(422, "; ".join(reasons))
        ff = binaries.ffmpeg()
        if ff is None:
            raise CommandError(
                422, "ffmpeg unavailable — preview rendering needs the "
                     "bundled toolchain")
        fps_num = int(edl.get("timebase", {}).get("num") or tl.fps_num)
        fps_den = int(edl.get("timebase", {}).get("den") or tl.fps_den)
        # Target geometry mirrors the adapter: the authoritative
        # 'source' canvas (max stored-probe dims across contributing
        # clips, even-rounded) fitted inside the profile box. The
        # adapter recomputes from fresh probes and refuses on drift.
        w = h = 0
        for c in edl.get("clips") or []:
            ver = session.execute(
                select(AssetVersion).where(
                    AssetVersion.sha256 == c["sha256"])).scalars() \
                .first()
            meta = ((ver.media_json or {}).get("probe") or {}) \
                if ver is not None else {}
            w = max(w, int(meta.get("width") or 0))
            h = max(h, int(meta.get("height") or 0))
        w -= w % 2
        h -= h % 2
        if w < 2 or h < 2:
            raise CommandError(
                422, "timeline has no resolvable source geometry")
        est_w, est_h = pvd.target_dims(w, h, profile)
        contract = pvd.contract_for(
            project_id=project.id, timeline_id=tl.id,
            timeline_revision=tl.revision, edl_sha256=edl_sha,
            start_frame=start, end_frame=end,
            fps_num=fps_num, fps_den=fps_den,
            width=est_w, height=est_h, profile=profile,
            encoder=tx.h264_encoder(ff["path"], supervise.run),
            toolchain=binaries.toolchain_info(),
            media_sha256s=[c["sha256"] for c in edl.get("clips") or []])
        req.update({
            "timeline_id": tl.id,
            "timeline_revision": tl.revision,
            "edl": edl,
            "edl_sha256": edl_sha,
            "start_frame": start,
            "end_frame": end,
            "profile": profile,
            "fingerprint": pvd.fingerprint(contract),
            "contract": contract,
            "est_output_bytes": 8_000_000 // 8
                * int((end - start) / (fps_num / fps_den) + 1),
        })
        # P-4 — the embedded EDL + contract make request size content-
        # dependent; the declared request bound is enforced, never
        # merely documented.
        if len(json.dumps(req, default=str).encode("utf-8")) \
                > pvd.MAX_REQUEST_BYTES:
            raise CommandError(
                422, "preview render request exceeds the "
                     f"{pvd.MAX_REQUEST_BYTES}-byte bound — "
                     "split the interval")
        return req
    if command_type in ("track.run", "track.retrack"):
        # AVEP-4-I1 — the request embeds the committed track state at
        # commit (execution truth, never preview echoes): per-track
        # base revision + anchor + method, the bounded interval, the
        # common pinned source and a versioned run contract whose
        # sha is the job's staleness/identity fingerprint.
        from app.domain import tracking as T
        from app.domain import tracking_store as ts
        if command_type == "track.retrack":
            track_ids = [str(payload.get("track_id") or "")]
        else:
            track_ids = [str(t) for t in payload.get("track_ids") or []]
        rows = []
        for tid in track_ids:
            try:
                rows.append(ts._track_row(session, project.id, tid))
            except KeyError:
                raise CommandError(
                    404, f"track '{tid}' not found in this project"
                ) from None
        first = rows[0]
        src = ts._spec_meta(first).get("source") or {}
        sframes = int(src.get("frames") or 0)
        ff, tf = payload.get("from_frame"), payload.get("to_frame")
        f0 = 0 if ff is None else int(ff)
        f1 = sframes if tf is None else int(tf)
        direction = payload.get("direction")
        if direction is None:
            direction = 0
        direction = (0 if direction in (0, "both")
                     else 1 if direction in (1, "forward")
                     else -1 if direction in (-1, "backward")
                     else direction)
        targets = []
        for r in rows:
            meta = ts._spec_meta(r)
            anchor = meta.get("anchor") or {}
            if anchor.get("frame") is None:
                raise CommandError(
                    422, f"track '{r.id}' has no anchor — an "
                         "automatic run needs an initialization "
                         "frame")
            targets.append({
                "track_id": r.id, "kind": r.kind,
                "base_revision": r.revision,
                "anchor": anchor,
                "method": meta.get("method") or T.default_method()})
        contract = {
            "schema": "atomic-track-run/v1",
            "project_id": project.id,
            "source": src,
            "interval": {"from_frame": f0, "to_frame": f1},
            "direction": direction,
            "targets": [
                {"track_id": t["track_id"], "kind": t["kind"],
                 "base_revision": t["base_revision"],
                 "anchor": t["anchor"], "method": t["method"]}
                for t in targets],
        }
        req.update({
            "track_ids": track_ids,
            "track_id": first.id,
            "source": src,
            "source_asset_id": first.source_asset_id,
            "interval": {"from_frame": f0, "to_frame": f1},
            "direction": direction,
            "targets": targets,
            "retrack": command_type == "track.retrack",
            "contract": contract,
            "fingerprint": hashlib.sha256(
                T.canonical_json(contract).encode("utf-8")
            ).hexdigest(),
        })
        if len(json.dumps(req, default=str).encode("utf-8")) \
                > T.MAX_JOB_PAYLOAD_BYTES:
            raise CommandError(
                422, "tracking request exceeds the "
                     f"{T.MAX_JOB_PAYLOAD_BYTES}-byte bound")
        return req
    if command_type == "asset.proxy.generate":
        # P-3 — the versioned contract and derivation fingerprint are
        # composed at commit (execution truth), never echoed from the
        # preview payload: a stale preview can't smuggle an old source
        # sha or a weakened contract.
        from app.db import models as _m
        from app.domain import proxy as pxd
        from app.domain.media import binaries, supervise
        from app.domain import timeline_export as tx2
        px_asset = session.get(_m.Asset, payload.get("asset_id") or "")
        px_ver = session.get(_m.AssetVersion, px_asset.current_version_id)
        px_probe = (px_ver.media_json or {}).get("probe") or {}
        profile = payload.get("profile") or pxd.DEFAULT_PROFILE
        ff = binaries.ffmpeg()
        if ff is None:
            raise CommandError(
                422, "ffmpeg unavailable — proxy generation needs the "
                     "bundled toolchain")
        contract = pxd.contract_for(
            px_ver.sha256, px_probe, profile,
            encoder=tx2.h264_encoder(ff["path"], supervise.run),
            toolchain=binaries.toolchain_info())
        req.update({
            "profile": profile,
            "source_version_id": px_ver.id,
            "source_sha256": px_ver.sha256,
            "fingerprint": pxd.fingerprint(contract),
            "contract": contract,
            "regenerate": bool(payload.get("regenerate")),
        })
        return req
    if command_type == "shot.generate":
        # C4-B — compose the shot's bindings into an existing image
        # command, then let that pipeline build its own request (caps,
        # refs, est, provenance). Nothing about the pipeline is
        # duplicated — the request IS the inner command's request plus
        # shot.generate provenance.
        _shot, _inner, _composed = _compose_shot_generate(
            session, project, payload)
        req = _job_request(session, project, _inner, _composed,
                           storage=storage)
        req["origin_command_type"] = "shot.generate"
        req["shot_generate"] = {
            "shot_id": _shot.id, "scene_id": _shot.scene_id,
            "reference_set_id": _composed.get("reference_set_id"),
            # C5-C — composition record travels in provenance.
            "prompt_context": _composed.get("prompt_context"),
            "user_prompt": _composed.get("user_prompt"),
        }
        return req
    if command_type == "shot.video":
        # C4-D — compose the shot's bindings into a real generate.video
        # request; same engine, same admission, plus shot provenance.
        _shot, _inner, _composed = _compose_shot_video(
            session, project, payload)
        req = _job_request(session, project, _inner, _composed,
                           storage=storage)
        req["origin_command_type"] = "shot.video"
        req["shot_video"] = {
            "shot_id": _shot.id, "scene_id": _shot.scene_id,
            "source_asset_id": _composed.get("image_asset_id"),
            "model_key": _composed.get("model_key"),
            # C5-C — composition record travels in provenance.
            "prompt_context": _composed.get("prompt_context"),
            "user_prompt": _composed.get("user_prompt"),
        }
        return req
    if command_type == "keyframe.generate":
        # A3 — composed at request-build time (execution, not preview)
        # exactly like shot.generate: the approval pins are re-checked
        # here against current state.
        _kf, req = _compose_keyframe_generate(session, project, payload)
        return req
    if command_type == "clip.generate":
        # A4 — same build-time composition + pin re-check as
        # keyframe.generate.
        _c, req = _compose_clip_generate(session, project, payload)
        return req
    if command_type == "dialogue.generate":
        # A5 — same build-time composition + pin re-check; the
        # resolved voice + deterministic duration are fixed here.
        req = _compose_dialogue_generate(session, project, payload)
        return req
    if command_type == "generate.image.mock":
        req = {"prompt": payload["prompt"], "seed": payload.get("seed", 0)}
        if payload.get("shot_id"):
            req["shot_id"] = payload["shot_id"]
        req["set_thumbnail"] = bool(payload.get("set_thumbnail"))
    elif command_type in ("generate.image", "generate.image.persistent"):
        from app.domain import compatibility, lora_tags, model_catalog
        spec = model_catalog.get(payload.get("model_key") or "")
        loras = []
        if payload.get("loras"):
            # G2-B — pinned selections from the shot/keyframe compose are
            # re-validated here (idempotent); direct generate.image calls
            # get the same checks with no cast context. Persistent LoRA
            # stays refused until B-2 verifies server-side switching.
            if command_type == "generate.image.persistent":
                raise CommandError(
                    422, "LoRA adapters are supported on the 'sdcpp' "
                         "subprocess adapter only — persistent-server "
                         "LoRA is deferred")
            shot = session.get(Shot, payload["shot_id"]) \
                if payload.get("shot_id") else None
            if shot is not None and shot.project_id != project.id:
                shot = None
            loras = check_loras(session, project, payload["loras"],
                                 spec, shot=shot)
            lora_prompt_guard(
                payload["prompt"], payload.get("negative_prompt") or "")
        req = {
            "command_type": command_type,
            "model_key": payload["model_key"],
            "prompt": payload["prompt"],
            "negative_prompt": payload.get("negative_prompt") or "",
            "width": int(payload.get("width", 512)),
            "height": int(payload.get("height", 512)),
            "steps": int(payload.get("steps", 25)),
            "cfg": float(payload.get("cfg", 7.0)),
            "seed": payload.get("seed", -1),
            "sampler": payload.get("sampler"),
            "batch": int(payload.get("batch", 1)),
            "device": payload.get("device", "auto"),
            "runtime_flavor": payload.get("runtime_flavor"),
            "shot_id": payload.get("shot_id"),
            "scene_id": payload.get("scene_id"),
            "set_thumbnail": bool(payload.get("set_thumbnail")),
            "residency_mode": payload.get("residency_mode"),
            "memory_risk_acknowledged": bool(payload.get("memory_risk_acknowledged")),
            # G2-A — shot.generate composes onto this pipeline; the
            # resolved target + adapter must survive into the request or
            # commit would dispatch the JOB_COMMANDS default instead.
            "execution_target": payload.get("execution_target"),
            "local_adapter_id": payload.get("local_adapter_id"),
            "loras": loras,
            "runtime_prompt_sha256": (lora_tags.runtime_prompt_sha256(
                payload["prompt"], loras) if loras
                else payload.get("runtime_prompt_sha256")),
            "est_vram_bytes": ((compatibility.estimate_vram(
                spec, int(payload.get("width", 512)), int(payload.get("height", 512)),
                int(payload.get("batch", 1)), payload.get("residency_mode")) or 0)
                + LORA_VRAM_OVERHEAD_BYTES * len(loras)) if spec else None,
            # models without a CPU path must stay queued (honest), not burn CPU
            "allow_cpu": bool(spec.capabilities.get("cpu_fallback")) if spec else True,
        }
    elif command_type == "generate.text.cloud":
        from app.domain import bridge as _bridge
        from app.domain import cloud_cost as _cc
        provider = _bridge.get_provider(payload["provider_key"])
        model = _cc.pick_text_model(provider, payload.get("model_id"))
        strat = _cc.t1_text_strategy(provider)
        est = _cc.estimate_text_cost(model, payload["prompt"])
        req = {
            "command_type": command_type,
            "provider_key": provider["key"],
            "model_id": model["id"],
            "strategy_id": strat["strategy_id"],
            "prompt": payload["prompt"],
            "execution_target": "cloud",
            "est_cost_usd": est["est_cost_usd"],
            "est_input_tokens": est["est_input_tokens"],
            # The bound rides request_json too — the durable
            # SubmissionIntent reads it from the request (spend.admit
            # books the same value from payload at commit).
            "max_cost_usd": payload.get("max_cost_usd"),
            # Catalog rates for the REST adapter's usage→cost map —
            # a locally calculated basis, never provider billing.
            "cost_table": model.get("cost_table"),
            "max_output_tokens": payload.get("max_output_tokens"),
            "cost_is_estimate": True,
            "data_out": _cc.data_out_summary(provider, payload["prompt"]),
            "simulated": True,
        }
    elif command_type == "generate.image.cloud":
        from app.domain import bridge as _bridge
        from app.domain import cloud_cost as _cc
        from app.domain.workers.rest_image_providers import (
            IMAGE_REST_KEYS)
        provider = _bridge.get_provider(payload.get("provider_key"))
        if provider is None:
            raise CommandError(404, "provider not found in catalog")
        if payload.get("provider_key") not in IMAGE_REST_KEYS:
            raise CommandError(
                422, f"no image contract implemented for provider "
                     f"'{payload.get('provider_key')}'")
        prompt = (payload.get("prompt") or "").strip()
        if not prompt:
            raise CommandError(422, "prompt is required")
        model = _cc.pick_image_model(provider, payload.get("model_id"))
        strat = _cc.t1_image_strategy(provider)
        if model is None or strat is None:
            raise CommandError(
                422, "provider has no documented image strategy/model")
        est = _cc.estimate_image_cost(
            model, count=1, size=payload.get("size"),
            quality=payload.get("quality"), prompt=prompt)
        if est["est_cost_usd"] is None:
            raise CommandError(422, "pricing_unavailable")
        req = {
            "command_type": command_type,
            "provider_key": provider["key"],
            "model_id": model["id"],
            "strategy_id": strat["strategy_id"],
            "prompt": prompt,
            "negative_prompt": payload.get("negative_prompt") or "",
            "execution_target": "cloud",
            "size": payload.get("size"),
            "quality": payload.get("quality"),
            "seed": payload.get("seed"),
            "count": 1,
            "est_cost_usd": est["est_cost_usd"],
            "max_cost_usd": payload.get("max_cost_usd"),
            "cost_table": model.get("cost_table"),
            "cost_is_estimate": True,
            "data_out": _cc.data_out_summary(provider, prompt),
            "simulated": True,
            # Filmmaking linkage — passthrough into request_json and the
            # asset provenance; no schema change needed.
            "scene_id": payload.get("scene_id"),
            "shot_id": payload.get("shot_id"),
            "character_id": payload.get("character_id"),
            "world_id": payload.get("world_id"),
            "location_id": payload.get("location_id"),
            "reference_asset_id": payload.get("reference_asset_id"),
        }
    elif command_type == "generate.image.img2img":
        # C3-D2 — resolve source/reference CAS payloads at commit time:
        # existence + project ownership + kind were checked at preview,
        # and every byte payload passes the image-safety decode gate
        # here again before the job row is written. The job stores CAS
        # paths + content hashes (never raw bytes); the adapter reads,
        # re-inspects, and base64s them into the provider-shaped submit
        # body at run time. Source-to-output lineage is recorded in the
        # output asset's provenance media (see _media_extra).
        from app.db.models import Asset
        from app.domain import bridge as _bridge
        from app.domain import cloud_cost as _cc
        from app.domain import image_safety
        provider = _bridge.get_provider(payload.get("provider_key"))
        if provider is None:
            raise CommandError(404, "provider not found in catalog")
        model = _cc.pick_image_model(provider, payload.get("model_id"))
        strat = _cc.t1_image_strategy(provider)
        if model is None or strat is None:
            raise CommandError(
                422, "provider has no documented image strategy/model")
        # Commit-time capability gate — a direct commit must not bypass
        # the declared/implemented contract checks preview performed.
        from app.domain.providers import catalog as _pc
        from app.domain.workers.rest_image_providers import IMAGE_SPECS
        caps = _pc.model_editing_caps(provider["key"], model["id"])
        if not caps.get("img2img"):
            raise CommandError(
                422, f"model '{model['id']}' does not declare img2img "
                     "editing support")
        _spec = IMAGE_SPECS.get(provider["key"])
        if _spec is None or _spec.edit_path is None:
            raise CommandError(
                422, "no img2img edits contract implemented for provider "
                     f"'{provider['key']}'")
        est = _cc.estimate_image_cost(
            model, count=1, size=payload.get("size"),
            quality=payload.get("quality"),
            prompt=(payload.get("prompt") or "").strip())
        if est["est_cost_usd"] is None:
            raise CommandError(422, "pricing_unavailable")

        def _resolve_image(aid: str, label: str) -> tuple:
            return _resolve_project_image(session, storage, project,
                                          aid, label)

        src, src_path = _resolve_image(
            payload.get("source_asset_id") or "", "source image")
        # Commit-time re-check of the preview gates — a direct commit
        # must not carry a combination preview would have refused.
        ref_set = None
        if payload.get("reference_set_id"):
            if payload.get("reference_asset_ids"):
                raise CommandError(
                    422, "reference_set_id and reference_asset_ids "
                         "are mutually exclusive")
            try:
                ref_set, entries, refset_weights = _refset_refs(
                    session, project, payload)
            except KeyError:
                raise CommandError(404, "reference set not found in this project") from None
            ref_ids = [e["asset_id"] for e in entries]
            # Stale-approval guard: if the caller previewed a resolved
            # set and it changed since, refuse rather than silently
            # generating against different references. Membership,
            # ordering, weights, and content hashes live in
            # expected_references; seed/revision live in expected_set.
            expected = payload.get("expected_references")
            if expected is not None and expected != entries:
                raise CommandError(
                    422, "reference set changed since preview — "
                         "re-preview the exact resolved references")
            expected_set = payload.get("expected_set")
            if expected_set is not None:
                current_set = {"id": ref_set.id, "seed": ref_set.seed,
                               "revision": ref_set.revision}
                if expected_set != current_set:
                    raise CommandError(
                        422, "reference set changed since preview — "
                             "re-preview the exact resolved references")
            weights = refset_weights
        else:
            ref_ids = list(payload.get("reference_asset_ids") or [])
            weights = payload.get("reference_weights") or []
        if len(ref_ids) > int(caps.get("max_reference_images") or 0):
            raise CommandError(
                422, "reference count exceeds the model's declared limit")
        if src.id in ref_ids or len(set(ref_ids)) != len(ref_ids):
            raise CommandError(
                422, "duplicate asset in source/references")
        if weights:
            if not caps.get("reference_weights"):
                raise CommandError(
                    422, "this model does not implement reference weights")
            if len(weights) != len(ref_ids):
                raise CommandError(
                    422, "reference_weights must match reference_asset_ids")
            for w in weights:
                _validate_reference_weight(w)
        refs, ref_paths, ref_shas = [], [], []
        for rid in ref_ids:
            r, rp = _resolve_image(rid, "reference image")
            refs.append(r.id)
            ref_paths.append(str(rp))
            ref_shas.append(r.sha256)
        req = {
            "command_type": command_type,
            "provider_key": provider["key"],
            "model_id": model["id"],
            "strategy_id": strat["strategy_id"],
            "mode": "img2img",
            "prompt": (payload.get("prompt") or "").strip(),
            "negative_prompt": payload.get("negative_prompt") or "",
            "execution_target": "cloud",
            "size": payload.get("size"),
            "quality": payload.get("quality"),
            # C4-A — the set's pinned seed is guidance used only when no
            # explicit seed was given; never an identity guarantee.
            "seed": payload.get("seed")
                if payload.get("seed") is not None
                else (ref_set.seed if ref_set else None),
            "count": 1,
            "est_cost_usd": est["est_cost_usd"],
            "max_cost_usd": payload.get("max_cost_usd"),
            "cost_table": model.get("cost_table"),
            "cost_is_estimate": True,
            "data_out": _cc.data_out_summary(
                provider, (payload.get("prompt") or "").strip()),
            "simulated": True,
            "source_asset_id": src.id,
            "source_sha256": src.sha256,
            "source_path": str(src_path),
            "reference_asset_ids": refs,
            "reference_paths": ref_paths,
            "reference_sha256": ref_shas,
            "reference_weights": weights,
            # C4-A provenance: which set produced the resolved list.
            "reference_set_id": ref_set.id if ref_set else None,
            "reference_set_revision": ref_set.revision if ref_set else None,
            "scene_id": payload.get("scene_id"),
            "shot_id": payload.get("shot_id"),
            "character_id": payload.get("character_id"),
            "world_id": payload.get("world_id"),
            "location_id": payload.get("location_id"),
        }
    elif command_type == "generate.image.edit":
        # C3-D3 — commit-time re-validation: capability gates, mask
        # convention (exact dims match, editable region), and outpaint
        # bounds are all checked here against the real CAS payloads so a
        # direct commit cannot bypass preview's refusals.
        from app.domain import bridge as _bridge
        from app.domain import cloud_cost as _cc
        from app.domain import image_edit, image_safety
        from app.domain.providers import catalog as _pc
        from app.domain.workers.rest_image_providers import IMAGE_SPECS
        operation = payload.get("operation")
        if operation not in ("inpaint", "outpaint"):
            raise CommandError(422, "operation must be 'inpaint' or 'outpaint'")
        cap_key = "mask_inpaint" if operation == "inpaint" else "outpaint"
        provider = _bridge.get_provider(payload.get("provider_key"))
        if provider is None:
            raise CommandError(404, "provider not found in catalog")
        model = _cc.pick_image_model(provider, payload.get("model_id"))
        strat = _cc.t1_image_strategy(provider)
        if model is None or strat is None:
            raise CommandError(
                422, "provider has no documented image strategy/model")
        caps = _pc.model_editing_caps(provider["key"], model["id"])
        if not caps.get(cap_key):
            raise CommandError(
                422, f"model '{model['id']}' does not declare {operation} "
                     "editing support")
        _spec = IMAGE_SPECS.get(provider["key"])
        _path = (_spec.inpaint_path if operation == "inpaint"
                 else _spec.outpaint_path) if _spec else None
        if _path is None:
            raise CommandError(
                422, f"no {operation} contract implemented for provider "
                     f"'{provider['key']}'")
        est = _cc.estimate_image_cost(
            model, count=1, size=payload.get("size"),
            quality=payload.get("quality"),
            prompt=(payload.get("prompt") or "").strip())
        if est["est_cost_usd"] is None:
            raise CommandError(422, "pricing_unavailable")
        src, src_path = _resolve_project_image(
            session, storage, project,
            payload.get("source_asset_id") or "", "source image")
        src_info = image_safety.inspect_image(src_path.read_bytes())
        extra_req: dict = {}
        if operation == "inpaint":
            mask, mask_path = _resolve_project_image(
                session, storage, project,
                payload.get("mask_asset_id") or "", "mask image")
            if mask.id == src.id:
                raise CommandError(
                    422, "mask must be a distinct asset from the source")
            try:
                image_edit.inspect_edit_mask(
                    mask_path.read_bytes(),
                    src_w=src_info.width, src_h=src_info.height)
            except Exception as exc:
                raise CommandError(422, f"invalid edit mask: {exc}")
            extra_req = {"mask_asset_id": mask.id,
                         "mask_sha256": mask.sha256,
                         "mask_path": str(mask_path)}
        else:
            try:
                out_w, out_h = int(payload.get("out_width")), int(payload.get("out_height"))
            except (TypeError, ValueError):
                raise CommandError(
                    422, "outpaint requires integer out_width/out_height")
            placement = payload.get("placement") or "center"
            try:
                image_edit.validate_outpaint(
                    src_info.width, src_info.height, out_w, out_h)
                pad = image_edit.compute_pad(
                    src_info.width, src_info.height, out_w, out_h, placement)
            except Exception as exc:
                raise CommandError(422, f"invalid outpaint request: {exc}")
            extra_req = {"out_width": out_w, "out_height": out_h,
                         "placement": placement, "pad": pad}
        ref_ids = list(payload.get("reference_asset_ids") or [])
        if len(ref_ids) > int(caps.get("max_reference_images") or 0):
            raise CommandError(
                422, "reference count exceeds the model's declared limit")
        if src.id in ref_ids or len(set(ref_ids)) != len(ref_ids):
            raise CommandError(
                422, "duplicate asset in source/references")
        refs, ref_paths, ref_shas = [], [], []
        for rid in ref_ids:
            r, rp = _resolve_project_image(
                session, storage, project, rid, "reference image")
            refs.append(r.id)
            ref_paths.append(str(rp))
            ref_shas.append(r.sha256)
        req = {
            "command_type": command_type,
            "provider_key": provider["key"],
            "model_id": model["id"],
            "strategy_id": strat["strategy_id"],
            "mode": operation,
            "prompt": (payload.get("prompt") or "").strip(),
            "negative_prompt": payload.get("negative_prompt") or "",
            "execution_target": "cloud",
            "size": payload.get("size"),
            "quality": payload.get("quality"),
            "seed": payload.get("seed"),
            "count": 1,
            "est_cost_usd": est["est_cost_usd"],
            "max_cost_usd": payload.get("max_cost_usd"),
            "cost_table": model.get("cost_table"),
            "cost_is_estimate": True,
            "data_out": _cc.data_out_summary(
                provider, (payload.get("prompt") or "").strip()),
            "simulated": True,
            "source_asset_id": src.id,
            "source_sha256": src.sha256,
            "source_path": str(src_path),
            "reference_asset_ids": refs,
            "reference_paths": ref_paths,
            "reference_sha256": ref_shas,
            "scene_id": payload.get("scene_id"),
            "shot_id": payload.get("shot_id"),
            "character_id": payload.get("character_id"),
            "world_id": payload.get("world_id"),
            "location_id": payload.get("location_id"),
            **extra_req,
        }
    elif command_type == "generate.video":
        from app.domain import compatibility, model_catalog
        if payload.get("loras"):
            # G2-B — same fail-closed refusal as _check_video_generation;
            # covers composed/internal callers that bypass _validate.
            raise CommandError(
                422, "loras are image-adapter selections only — video "
                     "generation refuses rather than dropping them")
        spec = model_catalog.get(payload.get("model_key") or "")
        i2v_src = payload.get("image_asset_id")
        w, h = payload.get("width"), payload.get("height")
        if w is None and h is None:
            # C4-D review — for i2v, the default output size follows the
            # SOURCE's aspect (nearest catalog preset) rather than a
            # blind 832×480; explicit dims are validated elsewhere.
            w, h = _video_default_size(session, spec, i2v_src, storage)
        req = {
            "command_type": command_type,
            "model_key": payload["model_key"],
            "prompt": payload.get("prompt") or "",
            "negative_prompt": payload.get("negative_prompt") or "",
            "width": int(w),
            "height": int(h),
            "frames": int(payload.get("frames", 33)),
            "fps": int(payload.get("fps", 24)),
            "steps": int(payload.get("steps", 30)),
            "cfg": float(payload.get("cfg", 7.0)),
            "seed": payload.get("seed", -1),
            "sampler": payload.get("sampler"),
            "device": payload.get("device", "auto"),
            "runtime_flavor": payload.get("runtime_flavor"),
            "image_asset_id": payload.get("image_asset_id"),
            "shot_id": payload.get("shot_id"),
            "scene_id": payload.get("scene_id"),
            "residency_mode": payload.get("residency_mode"),
            "max_vram_gib": payload.get("max_vram_gib"),
            "memory_risk_acknowledged": bool(payload.get("memory_risk_acknowledged")),
            "est_vram_bytes": compatibility.estimate_vram(
                spec, int(w), int(h), 1,
                payload.get("residency_mode")) if spec else None,
            "allow_cpu": False,  # Wan-class video on CPU is days, not minutes
        }
        # i2v: resolve the project image asset to an on-disk path for the
        # worker via the CAS resolver (location root + blob rel_path);
        # pin the content hash so provenance records WHICH bytes drove it.
        if payload.get("image_asset_id"):
            from app.db.models import Asset
            a = session.get(Asset, payload["image_asset_id"])
            if a is not None:
                req["source_sha256"] = a.sha256
                if storage is not None:
                    p = storage.asset_path(session, a)
                    if p is not None:
                        req["image_path"] = str(p)
    if command_type == "backup.export":
        req["kind"] = payload.get("kind", "backup")
    if command_type == "bridge.import":
        import os
        import tempfile
        from pathlib import Path
        from app.domain import bridge as _bridge
        provider = _bridge.get_provider(payload["provider_key"])
        strat, _err = _bridge.resolve_strategy(
            provider, "import", payload.get("strategy_id"))
        req = {
            "command_type": command_type,
            "source_path": (payload.get("source_path") or "").strip() or None,
            "name": payload.get("name"),
            "kind": payload.get("kind", "other"),
            "external_source": {
                "provider_key": provider["key"],
                "strategy_id": strat["strategy_id"],
                "method": strat["method"],
                "note": (payload.get("note") or "")[:200],
            },
        }
        if req["kind"] == "text" and req["source_path"]:
            # Honest plain-text gate: ingest stores bytes verbatim — there
            # is no document extraction, so binary containers must never
            # be labeled readable text. BOM-prefixed files stay decodable.
            try:
                head = Path(req["source_path"]).read_bytes()[:4096]
            except OSError:
                head = b""  # missing files are reported by job validation
            is_bin = head.startswith((b"PK\x03\x04", b"%PDF-")) or (
                b"\x00" in head
                and not head.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")))
            if is_bin:
                raise CommandError(
                    422, "not a plain-text file — export Word/PDF documents "
                         "to .txt or .md before importing")
        if payload.get("content") is not None:
            # Clipboard payload → temp file the ops adapter ingests, then
            # deletes. The frontend passes content the user explicitly
            # pasted; the backend never reads the clipboard itself.
            fd, tmp = tempfile.mkstemp(prefix=_bridge.TMP_PREFIX, suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload["content"])
            req["source_path"] = tmp
            req["delete_source_after"] = True
            if not req["name"]:
                req["name"] = f"clipboard-import-{provider['key']}.txt"
    return req


def _delete_project_files(session: Session, project_id: str) -> None:
    """Delete blob files that become unreferenced after a project delete.
    A blob is unreferenced when no remaining AssetVersion points at it."""
    from app.db.models import AssetFile, AssetVersion, PreviewSegment, StorageLocation

    referenced = {
        row[0]
        for row in session.execute(select(AssetVersion.sha256).distinct()).all()
    }
    # P-3 — proxy blobs referenced by surviving projects' lifecycle rows
    # stay referenced too; a shared CAS blob must never be unlinked from
    # under another project's proxy.
    referenced.update(
        row[0] for row in session.execute(
            select(MediaProxy.proxy_sha256).where(
                MediaProxy.proxy_sha256 != "").distinct()).all())
    # P-4 — identical rule for rendered preview segments: a blob shared
    # with another project's segment row stays referenced until that
    # row is deleted.
    referenced.update(
        row[0] for row in session.execute(
            select(PreviewSegment.segment_sha256).where(
                PreviewSegment.segment_sha256 != "").distinct()).all())
    orphans = session.execute(
        select(AssetFile).where(AssetFile.sha256.notin_(referenced))
    ).scalars().all()
    for af in orphans:
        loc = session.get(StorageLocation, af.storage_location_id)
        if loc is not None:
            try:
                from app.domain.storage import safe_join
                path = safe_join(loc.root_path, af.rel_path)
                if path.exists() and BLOB_PREFIX in path.parts:
                    path.unlink()
            except OSError:
                pass
        session.delete(af)


BLOB_PREFIX = "blobs"


def undo(session: Session, project: Project, *, command_id: str) -> CreativeCommand:
    command = session.get(CreativeCommand, command_id)
    if command is None or command.project_id != project.id:
        raise CommandError(404, "command not found in this project")
    if command.status != "committed":
        raise CommandError(409, f"command already {command.status}")
    if command.command_type not in UNDOABLE:
        raise CommandError(
            409,
            "this command cannot be undone (completed generation/jobs are not reversible; "
            "external compute cannot be refunded)",
        )

    txn = session.execute(
        select(CommandTransaction).where(CommandTransaction.command_id == command.id)
    ).scalar_one_or_none()
    audit_json = (txn.audit_json or {}) if txn else {}
    before = audit_json.get("before", {})
    after = audit_json.get("after", {})

    if command.command_type == "prompt.set_text":
        draft = session.execute(
            select(PromptDraft).where(PromptDraft.project_id == project.id)
        ).scalar_one_or_none()
        if draft is not None:
            draft.text = before.get("text", draft.text)
    elif command.command_type == "project.rename":
        project.name = before.get("name", project.name)
    elif command.command_type == "project.update_settings":
        for f in PROJECT_SETTING_FIELDS:
            if f in before:
                setattr(project, f, before[f])
        if "settings" in before:
            project.settings_json = before["settings"]
    elif command.command_type.startswith(("scene.", "shot.", "entity.assets.",
                                          "keyframe.", "clip.",
                                          "dialogue.", "assembly.")):
        _undo_storyboard(session, project, command, before, after)
    elif command.command_type.startswith("track."):
        _undo_track(session, project, command, before, after)
    elif command.command_type.startswith("trackcamera."):
        _undo_trackcamera(session, project, command, before, after)
    elif command.command_type.startswith("mask."):
        _undo_mask(session, project, command, before, after)
    else:
        parts = _entity_parts(command.command_type)
        if parts:
            etype = parts[0]
            entity_id = before.get(f"{etype}_id")
            if entity_id:
                try:
                    entity = bibles.get_entity(session, etype, entity_id, project.id)
                except KeyError:
                    entity = None
                if entity is not None:
                    if "snapshot" in before:
                        snap = before["snapshot"]
                        col = bibles.DATA_COLUMNS[etype]
                        entity.name = snap["name"]
                        entity.summary = snap["summary"]
                        setattr(entity, col, snap.get(col) or {})
                        if etype == "location":
                            entity.world_id = snap.get("world_id")
                    elif "status" in before:
                        entity.status = before["status"]
                    entity.revision += 1
                    bibles.write_revision(
                        session, entity, command_id=command.id,
                        summary="Undo",
                    )

    command.status = "undone"
    session.add(
        AuditEvent(
            id=new_id(), project_id=project.id, event_type="command.undone",
            payload_json={"command_id": command.id},
        )
    )
    return command


def redo(session: Session, project: Project, *, command_id: str) -> CreativeCommand:
    """AVEP-4-I2 — canonical entity-command redo for governed mask
    operations: re-applies the committed after-state an undo reversed.
    The journal transition is undone -> committed; the audit record
    and command identity are preserved, not rewritten."""
    command = session.get(CreativeCommand, command_id)
    if command is None or command.project_id != project.id:
        raise CommandError(404, "command not found in this project")
    if command.status != "undone":
        raise CommandError(
            409, f"command is {command.status} — only an undone "
                 "command can be redone")
    if command.command_type not in REDOABLE:
        raise CommandError(
            409, "this command has no canonical redo — governed mask "
                 "and tracking-camera operations are the established "
                 "redoable entity commands")

    txn = session.execute(
        select(CommandTransaction).where(CommandTransaction.command_id == command.id)
    ).scalar_one_or_none()
    audit_json = (txn.audit_json or {}) if txn else {}
    before = audit_json.get("before", {})
    after = audit_json.get("after", {})

    if command.command_type.startswith("mask."):
        _redo_mask(session, project, command, before, after)
    elif command.command_type.startswith("trackcamera."):
        _redo_trackcamera(session, project, command, before, after)

    command.status = "committed"
    session.add(
        AuditEvent(
            id=new_id(), project_id=project.id, event_type="command.redone",
            payload_json={"command_id": command.id},
        )
    )
    return command


def _redo_mask(session: Session, project: Project,
               command: CreativeCommand, before: dict,
               after: dict) -> None:
    """AVEP-4-I2 — re-apply the committed after-state undo reversed:
    the after-snapshot lands exactly (symmetric to _undo_mask)."""
    from app.domain import mask_store as ms
    stack = after.get("mask_stack")
    if stack is not None:
        for ent in stack:
            try:
                r = ms._mask_row(session, project.id, ent["id"])
            except KeyError:
                continue
            r.position = ent["position"]
            r.revision += 1
            r.updated_at = utcnow()
            session.flush()
            ms._write_mask_revision(
                session, r, command_id=command.id,
                summary="Redo reorder")
        return
    mid = (after.get("mask") or {}).get("id")
    if not mid:
        return
    try:
        row = ms._mask_row(session, project.id, mid)
    except KeyError:
        return  # the mask itself is gone — nothing to restore
    am = after.get("mask") or {}
    ms.restore_mask_doc(session, row, {
        "doc": am.get("doc") or {},
        "name": am.get("name"),
        "enabled": am.get("enabled"),
        "position": am.get("position")})
    ms._write_mask_revision(session, row, command_id=command.id,
                            summary="Redo")


def _undo_track(session: Session, project: Project,
                command: CreativeCommand, before: dict,
                after: dict) -> None:
    """AVEP-4-I1 — reverse track mutations from their audit records:
    the committed track metadata + the bounded observation snapshot
    restore exactly (new rows die, deleted rows return)."""
    from app.domain import tracking_store as ts
    tid = (before.get("track") or {}).get("id") \
        or (after.get("track") or {}).get("id")
    if not tid:
        return
    try:
        row = ts._track_row(session, project.id, tid)
    except KeyError:
        return  # the track itself is gone — nothing to restore
    bstate = before.get("track") or {}
    bdoc = bstate.get("doc") or {}
    meta = ts._spec_meta(row)
    if bdoc.get("method") is not None:
        meta["method"] = bdoc["method"]
    if bdoc.get("anchor") is not None:
        meta["anchor"] = bdoc["anchor"]
    if bdoc.get("source") is not None:
        meta["source"] = bdoc["source"]
    row.spec_json = ts._spec_text(meta)
    if "enabled" in bstate:
        row.enabled = bool(bstate["enabled"])
    if "name" in bstate:
        row.name = bstate["name"]
    if before.get("track_obs") is not None:
        ts.restore_track_rows(session, row, before["track_obs"])
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    ts._write_track_revision(session, row, command_id=command.id,
                             summary="Undo")


def _undo_mask(session: Session, project: Project,
               command: CreativeCommand, before: dict,
               after: dict) -> None:
    """AVEP-4-I2 — reverse mask mutations from their audit records:
    the committed doc restores exactly; reorder restores the stack's
    positions row-by-row."""
    from app.domain import mask_store as ms
    stack = before.get("mask_stack")
    if stack is not None:
        for ent in stack:
            try:
                r = ms._mask_row(session, project.id, ent["id"])
            except KeyError:
                continue
            r.position = ent["position"]
            r.revision += 1
            r.updated_at = utcnow()
            session.flush()
            ms._write_mask_revision(
                session, r, command_id=command.id,
                summary="Undo reorder")
        return
    mid = (before.get("mask") or {}).get("id") \
        or (after.get("mask") or {}).get("id")
    if not mid:
        return
    try:
        row = ms._mask_row(session, project.id, mid)
    except KeyError:
        return  # the mask itself is gone — nothing to restore
    bm = before.get("mask") or {}
    ms.restore_mask_doc(session, row, {
        "doc": bm.get("doc") or {},
        "name": bm.get("name"),
        "enabled": bm.get("enabled"),
        "position": bm.get("position")})
    ms._write_mask_revision(session, row, command_id=command.id,
                            summary="Undo")


def _undo_trackcamera(session: Session, project: Project,
                      command: CreativeCommand, before: dict,
                      after: dict) -> None:
    """AVEP-4-I3 — reverse tracking-camera binding mutations from
    their audit records: the committed binding document restores
    exactly (spec + enabled + timeline scope)."""
    from app.domain import track_camera_store as tcs
    bid = (before.get("trackcamera") or {}).get("id") \
        or (after.get("trackcamera") or {}).get("id")
    if not bid:
        return
    try:
        row = tcs._binding_row(session, project.id, bid)
    except KeyError:
        return  # the binding itself is gone — nothing to restore
    b = before.get("trackcamera") or {}
    tcs.restore_binding_doc(session, row, {
        "spec": b.get("spec"),
        "enabled": b.get("enabled"),
        "timeline_id": b.get("timeline_id")})
    tcs._write_binding_revision(session, row, command_id=command.id,
                                summary="Undo")


def _redo_trackcamera(session: Session, project: Project,
                      command: CreativeCommand, before: dict,
                      after: dict) -> None:
    """AVEP-4-I3 — re-apply the committed after-state undo reversed:
    the after-snapshot lands exactly (symmetric to
    _undo_trackcamera)."""
    from app.domain import track_camera_store as tcs
    bid = (after.get("trackcamera") or {}).get("id")
    if not bid:
        return
    try:
        row = tcs._binding_row(session, project.id, bid)
    except KeyError:
        return  # the binding itself is gone — nothing to restore
    a = after.get("trackcamera") or {}
    tcs.restore_binding_doc(session, row, {
        "spec": a.get("spec"),
        "enabled": a.get("enabled"),
        "timeline_id": a.get("timeline_id")})
    tcs._write_binding_revision(session, row, command_id=command.id,
                                summary="Redo")


def _undo_storyboard(session: Session, project: Project, command: CreativeCommand,
                     before: dict, after: dict) -> None:
    """Reverse M2 mutations from their audit records."""
    from app.db.models import EntityAssetLink, Scene, SceneCharacter, Shot, ShotCharacter

    ct = command.command_type

    def get_scene() -> Scene | None:
        sid = after.get("scene_id") or before.get("scene_id") or command.target_id
        row = session.get(Scene, sid) if sid else None
        return row if row and row.project_id == project.id else None

    def get_shot() -> Shot | None:
        sid = after.get("shot_id") or before.get("shot_id") or command.target_id
        row = session.get(Shot, sid) if sid else None
        return row if row and row.project_id == project.id else None

    if ct in ("scene.update", "scene.archive", "scene.unarchive"):
        s = get_scene()
        if s is None:
            return
        if "snapshot" in before:
            snap = before["snapshot"]
            for f in sb.SCENE_FIELDS + ("status", "world_id", "location_id",
                                        "continuity_json", "position"):
                if f in snap:
                    setattr(s, f, snap[f])
            sb._restore_scene_cast(session, s, snap.get("cast") or [])
        elif "status" in before:
            s.status = before["status"]
        s.revision += 1
        s.updated_at = utcnow()
        session.flush()
        sb.write_scene_revision(session, s, command_id=command.id, summary="Undo")
        return

    if ct == "scene.move":
        for sid, pos in (before.get("scene_move", {}).get("positions") or {}).items():
            row = session.get(Scene, sid)
            if row and row.project_id == project.id:
                row.position = pos
        s = get_scene()
        if s is not None:
            s.revision += 1
            session.flush()
            sb.write_scene_revision(session, s, command_id=command.id, summary="Undo move")
        return

    if ct in ("shot.update", "shot.archive", "shot.unarchive"):
        sh = get_shot()
        if sh is None:
            return
        if "snapshot" in before:
            snap = before["snapshot"]
            for f in sb.SHOT_FIELDS + ("status", "scene_id", "location_id",
                                       "thumbnail_asset_id", "reference_set_id",
                                       "source_asset_id", "continuity_json",
                                       "planning_json", "position"):
                if f in snap:
                    setattr(sh, f, snap[f])
            sb._restore_shot_cast(session, sh, snap.get("cast") or [])
        elif "status" in before:
            sh.status = before["status"]
        sh.revision += 1
        sh.updated_at = utcnow()
        session.flush()
        sb.write_shot_revision(session, sh, command_id=command.id, summary="Undo")
        return

    if ct.startswith("keyframe."):
        from app.db.models import Keyframe
        from app.domain import keyframes as kd
        if ct == "keyframe.pin":
            # Pin mutates the shot's thumbnail — restore the shot's
            # before-snapshot exactly like shot.update undo.
            sh = get_shot()
            if sh is not None and before.get("shot_snapshot"):
                snap = before["shot_snapshot"]
                for f in sb.SHOT_FIELDS + ("status", "scene_id",
                                           "location_id",
                                           "thumbnail_asset_id",
                                           "reference_set_id",
                                           "source_asset_id",
                                           "continuity_json",
                                           "planning_json", "position"):
                    if f in snap:
                        setattr(sh, f, snap[f])
                sb._restore_shot_cast(session, sh, snap.get("cast") or [])
                sh.revision += 1
                sh.updated_at = utcnow()
                session.flush()
                sb.write_shot_revision(
                    session, sh, command_id=command.id,
                    summary="Undo pin")
            return
        kf_id = after.get("keyframe_id") or before.get("keyframe_id")
        kf = session.get(Keyframe, kf_id) if kf_id else None
        if kf is None or kf.project_id != project.id:
            return
        snap = before.get("snapshot")
        if snap:
            for f in ("role", "position", "frame_num", "frame_den",
                      "prompt", "negative_prompt", "settings_json",
                      "continuity_json", "result_asset_id",
                      "generate_job_id", "prompt_origin", "status"):
                if f in snap:
                    setattr(kf, f, snap[f])
        elif "status" in before:
            kf.status = before["status"]
        kf.revision += 1
        kf.updated_at = utcnow()
        session.flush()
        kd.write_keyframe_revision(
            session, kf, command_id=command.id, summary="Undo")
        return

    if ct.startswith("clip."):
        from app.db.models import MotionClip
        from app.domain import motion_clips as mc
        c_id = after.get("clip_id") or before.get("clip_id")
        c = session.get(MotionClip, c_id) if c_id else None
        if c is None or c.project_id != project.id:
            return
        snap = before.get("snapshot")
        if snap:
            for f in ("position", "start_keyframe_id", "end_keyframe_id",
                      "prompt", "negative_prompt", "motion_json",
                      "camera_json", "duration_frames", "fps_num",
                      "fps_den", "width", "height", "model_key", "seed",
                      "settings_json", "continuity_json",
                      "result_asset_id", "generate_job_id",
                      "prompt_origin", "status"):
                if f in snap:
                    setattr(c, f, snap[f])
        elif "status" in before:
            c.status = before["status"]
        c.revision += 1
        c.updated_at = utcnow()
        session.flush()
        mc.write_clip_revision(
            session, c, command_id=command.id, summary="Undo")
        return

    if ct.startswith("dialogue."):
        from app.db.models import DialogueSegment
        from app.domain import dialogue as dlg
        d_id = after.get("segment_id") or before.get("segment_id")
        d = session.get(DialogueSegment, d_id) if d_id else None
        if d is None or d.project_id != project.id:
            return
        snap = before.get("snapshot")
        if snap:
            for f in ("position", "sp_scene_id", "element_id",
                      "scene_id", "shot_id", "character_id", "text",
                      "direction", "voice_json", "language",
                      "pronunciation_json", "timing_json", "seed",
                      "model_key", "settings_json", "result_asset_id",
                      "generate_job_id", "status"):
                if f in snap:
                    setattr(d, f, snap[f])
        elif "status" in before:
            d.status = before["status"]
        d.revision += 1
        d.updated_at = utcnow()
        session.flush()
        dlg.write_segment_revision(
            session, d, command_id=command.id, summary="Undo")
        return

    if ct.startswith("assembly."):
        # A6 — plan rows reverse from their before-snapshot; a first
        # plan (snapshot=None) undoes by removing the row entirely.
        from app.db.models import AssemblyPlan
        from app.domain import assembly as asm
        p_id = after.get("plan_id") or command.target_id
        plan = session.get(AssemblyPlan, p_id) if p_id else None
        if plan is None or plan.project_id != project.id:
            return
        snap = before.get("snapshot")
        if ct == "assembly.plan":
            if snap is None:
                session.delete(plan)
                session.flush()
                return
            asm.restore_plan(session, plan, snap)
            plan.status = snap.get("status") or plan.status
        elif ct == "assembly.review":
            for it in asm.plan_items(session, plan.id):
                rec = (snap.get("items") or {}).get(it.id)
                if rec is not None:
                    it.review_status = rec["review_status"]
                    it.notes = rec["notes"]
                    it.revision += 1
                    it.updated_at = utcnow()
            plan.revision += 1
        session.flush()
        asm.write_plan_revision(
            session, plan, command_id=command.id, summary="Undo")
        return

    if ct == "shot.move":
        mv = before.get("shot_move", {})
        sh = get_shot()
        if sh is not None and mv.get("scene_id"):
            # Move back to the original scene, then restore positions in both.
            sh.scene_id = mv["scene_id"]
        for key in ("positions", "old_positions", "new_positions"):
            for sid, pos in (mv.get(key) or {}).items():
                row = session.get(Shot, sid)
                if row and row.project_id == project.id:
                    row.position = pos
        if sh is not None:
            # Its own position lives in whichever map covers its scene.
            for key in ("positions", "new_positions", "old_positions"):
                if sh.id in (mv.get(key) or {}):
                    sh.position = mv[key][sh.id]
                    break
            sh.revision += 1
            sh.updated_at = utcnow()
            session.flush()
            sb.write_shot_revision(session, sh, command_id=command.id, summary="Undo move")
        return

    if ct.endswith(".cast.assign"):
        row_id = (after.get("cast_row") or {}).get("id")
        for model in (SceneCharacter, ShotCharacter):
            row = session.get(model, row_id) if row_id else None
            if row is not None and row.project_id == project.id:
                session.delete(row)
                break
        _bump_parent_revision(session, project, command, ct)
        return

    if ct.endswith(".cast.update"):
        snap = before.get("cast_row") or {}
        for model in (SceneCharacter, ShotCharacter):
            row = session.get(model, snap.get("id", ""))
            if row is not None and row.project_id == project.id:
                for f in snap:
                    if f not in ("id", "created_at", "updated_at") and hasattr(row, f):
                        setattr(row, f, snap[f])
                break
        _bump_parent_revision(session, project, command, ct)
        return

    if ct.endswith(".cast.remove"):
        snap = before.get("cast_row") or {}
        model = SceneCharacter if ct.startswith("scene.") else ShotCharacter
        row = session.get(model, snap.get("id", ""))
        if row is None and snap:
            cols = {c.name for c in model.__table__.columns} - {"id", "created_at", "updated_at"}
            session.add(model(id=new_id(), **{k: v for k, v in snap.items() if k in cols}))
            session.flush()
        _bump_parent_revision(session, project, command, ct)
        return

    if ct == "entity.assets.link":
        link = session.get(EntityAssetLink, after.get("link_id") or "")
        if link is not None and link.project_id == project.id:
            session.delete(link)
        return

    if ct == "entity.assets.unlink":
        snap = before.get("link") or {}
        if snap and session.get(EntityAssetLink, snap.get("id", "")) is None:
            session.add(EntityAssetLink(
                id=new_id(), project_id=project.id,
                entity_type=snap["entity_type"], entity_id=snap["entity_id"],
                asset_id=snap["asset_id"], role=snap["role"],
                label=snap.get("label", ""), position=snap.get("position", 0),
                weight=snap.get("weight"),
            ))
        return

    if ct == "entity.assets.update":
        snap = before.get("link") or {}
        link = session.get(EntityAssetLink, snap.get("id", ""))
        if link is not None and link.project_id == project.id:
            link.label = snap.get("label", "")
            link.weight = snap.get("weight")
            session.flush()
        return

    if ct == "entity.assets.reorder":
        for pos, lid in enumerate(before.get("order") or []):
            link = session.get(EntityAssetLink, lid)
            if link is not None and link.project_id == project.id:
                link.position = pos
        session.flush()
        return


def _bump_parent_revision(session: Session, project: Project, command: CreativeCommand,
                          command_type: str) -> None:
    """After undoing a cast change, bump the parent scene/shot revision so
    history reflects it."""
    from app.db.models import Scene, Shot
    payload = command.payload_json or {}
    if command_type.startswith("scene."):
        parent = session.get(Scene, payload.get("scene_id") or "")
        if parent is not None and parent.project_id == project.id:
            parent.revision += 1
            parent.updated_at = utcnow()
            session.flush()
            sb.write_scene_revision(session, parent, command_id=command.id, summary="Undo cast change")
    else:
        parent = session.get(Shot, payload.get("shot_id") or "")
        if parent is not None and parent.project_id == project.id:
            parent.revision += 1
            parent.updated_at = utcnow()
            session.flush()
            sb.write_shot_revision(session, parent, command_id=command.id, summary="Undo cast change")


def new_idempotency_key() -> str:
    return str(uuid.uuid4())
