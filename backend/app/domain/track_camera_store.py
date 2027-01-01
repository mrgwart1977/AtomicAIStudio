"""AVEP-4-I3 — durable tracking-camera persistence and the governed
trackcamera.* op surface.

``tracking_camera_bindings`` rows are the physical representation of
the ``trackcamera/v1`` contract (``app.domain.track_camera``): one row
binds one camera to one versioned tracking-assisted camera
configuration — stable identity, own revision counter +
``entity_revisions`` trail. The camera_id is UNIQUE + RESTRICT: a
binding is never silently rebound and a tracked camera can never be
deleted out from under its configuration.

Targets are canonical ``atomic-track/v1`` identities (+ the clips they
observe) inside the spec document — project-scoped identities, NOT
foreign keys: a target on another timeline is deterministically
unavailable at evaluation — never silently reassigned; a deleted
target resolves through the configured loss policy. Bindings are
project entities like cameras and follows: they do NOT ride the
timeline snapshot/undo stack.

Mutual exclusion: at most one automatic camera-motion contribution
composes on a camera — an enabled ``camerafollow/v1`` and an enabled
``trackcamera/v1`` never coexist on the same camera (admission
refuses the second enable, on both sides).

Write path: entity commands (``trackcamera.*``) bump the binding's
own revision + ``entity_revisions`` trail — the same
preview→approval→commit semantics as every governed mutation.
"""
from __future__ import annotations

import copy
import functools
import json
import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    AssetVersion,
    Camera,
    CameraFollow,
    EntityRevision,
    TrackingCameraBinding,
    TrackingTrack,
    new_id,
    utcnow,
)
from app.domain import anim_store
from app.domain import track_camera as TC
from app.domain import tracking as T
from app.domain import tracking_store
from app.domain.timeline import TimelineError

PERSIST_VERSION = 1

# Same project-entity library bound as the camera/path/follow libs.
MAX_BINDINGS_PER_PROJECT = 64
SPEC_MAX_BYTES = TC.TRACK_MAX_SPEC_BYTES
BATCH_MAX_OPS = 128          # §20 governed-batch ceiling


class TrackCameraStoreError(TimelineError):
    """Persistence-boundary violation — same 422 surface as
    TimelineError/FollowStoreError."""


def _fail(msg: str) -> None:
    raise TrackCameraStoreError(msg)


def _op_str(v: Any, name: str) -> str:
    return anim_store._op_str(v, name)


def _op_int(v: Any, name: str, lo: int, hi: int) -> int:
    return anim_store._op_int(v, name, lo, hi)


def _op_bool(v: Any, name: str) -> bool:
    return anim_store._op_bool(v, name)


def _finite(v: Any) -> float:
    return anim_store._finite(v)


# ── rows ↔ contract ─────────────────────────────────────────────────

def _binding_row(session: Session, project_id: str, binding_id: str
                 ) -> TrackingCameraBinding:
    row = session.execute(
        select(TrackingCameraBinding).where(
            TrackingCameraBinding.id == (binding_id or ""),
            TrackingCameraBinding.project_id == project_id)
    ).scalar_one_or_none()
    if row is None:
        raise KeyError(f"tracking-camera binding '{binding_id}' "
                       "not found")
    return row


def _binding_for_camera(session: Session, camera_id: str
                        ) -> TrackingCameraBinding | None:
    return session.execute(
        select(TrackingCameraBinding).where(
            TrackingCameraBinding.camera_id == camera_id)
    ).scalar_one_or_none()


def binding_spec(row: TrackingCameraBinding) -> dict:
    """Validated spec for one row — decode + full contract check."""
    try:
        raw = json.loads(row.spec_json or "{}")
    except (TypeError, ValueError) as exc:
        _fail(f"tracking-camera binding {row.id}: malformed spec_json "
              f"({exc})")
    try:
        return TC.validate_spec(raw)
    except TC.TrackCameraError as exc:
        _fail(f"tracking-camera binding {row.id}: {exc}")


def binding_state(row: TrackingCameraBinding) -> dict:
    return {"id": row.id, "camera_id": row.camera_id,
            "timeline_id": row.timeline_id,
            "contract": row.contract, "enabled": bool(row.enabled),
            "spec": binding_spec(row), "revision": row.revision,
            "created_at": str(row.created_at),
            "updated_at": str(row.updated_at)}


def list_bindings(session: Session, project_id: str) -> list[dict]:
    rows = session.execute(
        select(TrackingCameraBinding).where(
            TrackingCameraBinding.project_id == project_id)
        .order_by(TrackingCameraBinding.id)).scalars().all()
    return [binding_state(r) for r in rows]


def _spec_text(spec: dict) -> str:
    text = TC.canonical_spec_json(spec)
    if len(text.encode("utf-8")) > SPEC_MAX_BYTES:
        _fail(f"tracking-camera spec exceeds {SPEC_MAX_BYTES} bytes")
    return text


def _write_binding_revision(session: Session,
                            row: TrackingCameraBinding, *,
                            command_id: str | None = None,
                            summary: str = "") -> None:
    session.add(EntityRevision(
        entity_type="tracking_camera_binding", entity_id=row.id,
        project_id=row.project_id, revision=row.revision,
        snapshot_json=binding_state(row), summary=summary,
        command_id=command_id))


def _check_target_refs(session: Session, project_id: str,
                       spec: dict) -> None:
    """Every target's track must exist in THIS project; a declared
    clip override must also resolve in-project (cross-owner refs
    refuse — never silently dropped). Timeline placement is an
    evaluation property, not a referential one."""
    from app.db.models import TimelineClip
    for t in spec["targets"]:
        trow = session.execute(
            select(TrackingTrack.id).where(
                TrackingTrack.id == t["track_id"],
                TrackingTrack.project_id == project_id)
        ).scalar_one_or_none()
        if trow is None:
            _fail(f"tracking-camera target track '{t['track_id']}' "
                  "not found in this project")
        if t.get("clip_id") is not None:
            crow = session.execute(
                select(TimelineClip.id).where(
                    TimelineClip.id == t["clip_id"],
                    TimelineClip.project_id == project_id)
            ).scalar_one_or_none()
            if crow is None:
                _fail(f"tracking-camera target clip '{t['clip_id']}' "
                      "not found in this project")


def _check_timeline(session: Session, project_id: str,
                    timeline_id: str) -> None:
    """A declared timeline scope must resolve inside THIS project —
    the binding's temporal applicability is project-owned only."""
    from app.db.models import Timeline
    tl = session.execute(
        select(Timeline.id).where(
            Timeline.id == timeline_id,
            Timeline.project_id == project_id)
    ).scalar_one_or_none()
    if tl is None:
        _fail(f"timeline '{timeline_id}' not found in this project")


def _check_enable_exclusive(session: Session, camera_id: str,
                            enabled: bool) -> None:
    """Mutual exclusion: an enabled camerafollow/v1 and an enabled
    trackcamera/v1 never coexist on one camera — only one automatic
    camera-motion contribution may compose."""
    if not enabled:
        return
    fol = session.execute(
        select(CameraFollow).where(
            CameraFollow.camera_id == camera_id)
    ).scalar_one_or_none()
    if fol is not None and fol.enabled:
        _fail(f"camera '{camera_id}' has an enabled camera-follow — "
              "disable it before enabling a tracking-camera binding "
              "(one automatic camera-motion contribution per camera)")


def follow_conflicts_enable(session: Session, camera_id: str
                            ) -> bool:
    """Reciprocal check used by the camerafollow planner: True when
    the camera already carries an ENABLED tracking-camera binding."""
    row = _binding_for_camera(session, camera_id)
    return row is not None and bool(row.enabled)


def create_binding(session: Session, project_id: str, camera: Camera, *,
                   spec: Any = None, enabled: bool = False,
                   timeline_id: str | None = None,
                   command_id: str | None = None,
                   summary: str = "") -> TrackingCameraBinding:
    """Bind a fresh tracking-camera configuration to a camera —
    created DISABLED by default (governed enable is a separate op,
    matching the camera/follow conventions)."""
    if not isinstance(enabled, bool):
        _fail("enabled must be a boolean")
    if _binding_for_camera(session, camera.id) is not None:
        _fail(f"camera '{camera.id}' already has a tracking-camera "
              "binding")
    if timeline_id is not None:
        _check_timeline(session, project_id, timeline_id)
    try:
        specd = TC.empty_spec() if spec is None else TC.validate_spec(
            spec)
    except TC.TrackCameraError as exc:
        _fail(str(exc))
    _check_target_refs(session, project_id, specd)
    _check_enable_exclusive(session, camera.id, enabled)
    n = session.execute(
        select(TrackingCameraBinding).where(
            TrackingCameraBinding.project_id == project_id)
    ).scalars().all()
    if len(n) >= MAX_BINDINGS_PER_PROJECT:
        _fail(f"at most {MAX_BINDINGS_PER_PROJECT} tracking-camera "
              "bindings per project")
    row = TrackingCameraBinding(
        project_id=project_id, camera_id=camera.id,
        timeline_id=timeline_id, contract=TC.CONTRACT,
        enabled=enabled, spec_json=_spec_text(specd))
    session.add(row)
    session.flush()
    _write_binding_revision(session, row, command_id=command_id,
                            summary=summary
                            or "Created tracking-camera binding")
    return row


def update_binding(session: Session, row: TrackingCameraBinding, *,
                   spec: Any = None, enabled: bool | None = None,
                   timeline_id: str | None | object = ...,
                   command_id: str | None = None,
                   summary: str = "") -> TrackingCameraBinding:
    if spec is not None:
        try:
            specd = TC.validate_spec(spec)
        except TC.TrackCameraError as exc:
            _fail(str(exc))
        _check_target_refs(session, row.project_id, specd)
        row.spec_json = _spec_text(specd)
    if timeline_id is not ...:
        if timeline_id is not None:
            _check_timeline(session, row.project_id, timeline_id)
        row.timeline_id = timeline_id
    if enabled is not None:
        if not isinstance(enabled, bool):
            _fail("enabled must be a boolean")
        _check_enable_exclusive(session, row.camera_id, enabled)
        row.enabled = enabled
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_binding_revision(session, row, command_id=command_id,
                            summary=summary
                            or "Updated tracking-camera binding")
    return row


def duplicate_binding(session: Session, row: TrackingCameraBinding, *,
                      camera: Camera,
                      command_id: str | None = None,
                      summary: str = "") -> TrackingCameraBinding:
    """Copy a binding onto a different camera — the copy keeps the
    spec (targets keep their references; project duplication remaps
    them through the track/clip id maps)."""
    if _binding_for_camera(session, camera.id) is not None:
        _fail(f"camera '{camera.id}' already has a tracking-camera "
              "binding")
    new = TrackingCameraBinding(
        project_id=row.project_id, camera_id=camera.id,
        timeline_id=row.timeline_id, contract=row.contract,
        enabled=False, spec_json=row.spec_json)
    session.add(new)
    session.flush()
    _write_binding_revision(session, new, command_id=command_id,
                            summary=summary
                            or "Duplicated tracking-camera binding")
    return new


def delete_binding(session: Session, row: TrackingCameraBinding
                   ) -> None:
    session.delete(row)
    session.flush()


def restore_binding_doc(session: Session,
                        row: TrackingCameraBinding,
                        before: dict) -> None:
    """Undo/redo restore — the committed binding document lands back
    exactly (spec, enabled, timeline scope); the revision trail is
    written by the caller (one journal entry per undo/redo)."""
    if "spec" in before:
        specd = TC.validate_spec(before["spec"]
                                 or {"version": TC.SCHEMA_VERSION})
        _check_target_refs(session, row.project_id, specd)
        row.spec_json = _spec_text(specd)
    if "timeline_id" in before:
        row.timeline_id = before["timeline_id"]
    if "enabled" in before:
        row.enabled = bool(before["enabled"])
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()


def count_camera_bindings(session: Session, camera_id: str) -> int:
    """Referential check for camera delete — RESTRICT semantics made
    graceful: a tracked camera refuses deletion until the binding is
    deleted first (never silently dropped)."""
    rows = session.execute(
        select(TrackingCameraBinding).where(
            TrackingCameraBinding.camera_id == camera_id)
    ).scalars().all()
    return len(rows)


def copy_project_bindings(session: Session, src_project_id: str,
                          dst_project_id: str,
                          camera_idmap: dict[str, str],
                          timeline_idmap: dict[str, str],
                          clip_idmap: dict[str, str],
                          track_idmap: dict[str, str]) -> None:
    """Project duplication — every binding copies under its copied
    camera; track + clip ids inside the spec remap through the
    caller's maps (unmapped ids carry over — deterministic, never
    silently bound to an unrelated original-project track)."""
    for r in session.execute(
            select(TrackingCameraBinding).where(
                TrackingCameraBinding.project_id == src_project_id)
    ).scalars().all():
        new_cam = camera_idmap.get(r.camera_id)
        if new_cam is None:
            continue
        spec = binding_spec(r)
        for t in spec["targets"]:
            t["track_id"] = track_idmap.get(t["track_id"],
                                            t["track_id"])
            if t.get("clip_id"):
                t["clip_id"] = clip_idmap.get(t["clip_id"],
                                              t["clip_id"])
        session.add(TrackingCameraBinding(
            id=new_id(), project_id=dst_project_id, camera_id=new_cam,
            timeline_id=timeline_idmap.get(r.timeline_id),
            contract=r.contract, enabled=r.enabled,
            spec_json=TC.canonical_spec_json(spec)))
    session.flush()


def delete_project_bindings(session: Session, project_id: str
                            ) -> None:
    """project.delete pre-cascade — the entity-store convention."""
    for r in session.execute(
            select(TrackingCameraBinding).where(
                TrackingCameraBinding.project_id == project_id)
    ).scalars().all():
        session.delete(r)
    session.flush()


# ── governed binding operations (UCC surface) ───────────────────────
#
# Ops stage on a copy of the normalized spec — the same
# preview→approval→commit semantics as camera_follow_store.plan ops.
TRACKCAMERA_OP_NAMES = (
    "tcam.enable", "tcam.disable",
    "tcam.targets", "tcam.target.add", "tcam.target.remove",
    "tcam.target.weight", "tcam.target.priority",
    "tcam.target.required", "tcam.target.anchor",
    "tcam.target.repin",
    "tcam.preset", "tcam.anchor", "tcam.offset",
    "tcam.headroom", "tcam.leadroom", "tcam.safe_margins",
    "tcam.strength",
    "tcam.smooth", "tcam.deadzone", "tcam.damping",
    "tcam.motion", "tcam.axes",
    "tcam.zoom",
    "tcam.confidence",
    "tcam.loss", "tcam.revision_policy",
    "tcam.window",
    "tcam.override",
    "tcam.reset")

_TRACKCAMERA_OP_FIELDS: dict[str, frozenset] = {
    "tcam.enable": frozenset({"op"}),
    "tcam.disable": frozenset({"op"}),
    "tcam.targets": frozenset({"op", "targets"}),
    "tcam.target.add": frozenset({"op", "track_id", "clip_id",
                                  "weight", "priority", "required",
                                  "anchor", "track_revision"}),
    "tcam.target.remove": frozenset({"op", "track_id"}),
    "tcam.target.weight": frozenset({"op", "track_id", "weight"}),
    "tcam.target.priority": frozenset({"op", "track_id", "priority"}),
    "tcam.target.required": frozenset({"op", "track_id", "required"}),
    "tcam.target.anchor": frozenset({"op", "track_id", "u", "v"}),
    "tcam.target.repin": frozenset({"op", "track_id"}),
    "tcam.preset": frozenset({"op", "preset"}),
    "tcam.anchor": frozenset({"op", "u", "v"}),
    "tcam.offset": frozenset({"op", "u", "v", "x", "y"}),
    "tcam.headroom": frozenset({"op", "mode", "fraction"}),
    "tcam.leadroom": frozenset({"op", "mode", "fraction", "direction"}),
    "tcam.safe_margins": frozenset({"op", "x", "y"}),
    "tcam.strength": frozenset({"op", "strength"}),
    "tcam.smooth": frozenset({"op", "tau_seconds"}),
    "tcam.deadzone": frozenset({"op", "w", "h"}),
    "tcam.damping": frozenset({"op", "damping"}),
    "tcam.motion": frozenset({"op", "max_speed", "max_accel"}),
    "tcam.axes": frozenset({"op", "axes"}),
    "tcam.zoom": frozenset({"op", "enabled", "occupancy", "padding",
                            "min_zoom", "max_zoom", "tau_seconds",
                            "dead_zone", "max_rate", "max_accel"}),
    "tcam.confidence": frozenset({"op", "min"}),
    "tcam.loss": frozenset({"op", "policy", "hold_max_frames",
                            "reacquire_frames", "min_valid_targets"}),
    "tcam.revision_policy": frozenset({"op", "policy"}),
    "tcam.window": frozenset({"op", "from_frame", "to_frame"}),
    "tcam.override": frozenset({"op", "enabled", "dx", "dy",
                                "zoom_scale", "contribution_enabled"}),
    "tcam.reset": frozenset({"op", "keep_targets"}),
}


def _normalize_binding_op(raw: Any, idx: int) -> dict:
    if not isinstance(raw, dict):
        _fail(f"operation {idx} must be an object")
    name = raw.get("op")
    if name not in TRACKCAMERA_OP_NAMES:
        _fail(f"operation {idx}: unknown tracking-camera operation "
              f"'{name}'")
    extra = set(raw) - _TRACKCAMERA_OP_FIELDS[name]
    if extra:
        _fail(f"operation {idx}: unknown field(s) "
              + ", ".join(sorted(extra)))
    o: dict[str, Any] = {"op": name}
    if name == "tcam.targets":
        o["targets"] = raw.get("targets")
        return o  # contract validation inside the staged spec
    if name in ("tcam.target.add", "tcam.target.remove",
                "tcam.target.weight", "tcam.target.priority",
                "tcam.target.required", "tcam.target.anchor",
                "tcam.target.repin"):
        o["track_id"] = _op_str(raw.get("track_id"), "track_id")
        if name == "tcam.target.add":
            cid = raw.get("clip_id")
            o["clip_id"] = None if cid is None else _op_str(
                cid, "clip_id")
            o["weight"] = _finite(raw.get("weight", 1.0))
            if raw.get("priority") is not None:
                o["priority"] = _op_int(raw["priority"], "priority",
                                        -(1 << 20), 1 << 20)
            if raw.get("required") is not None:
                o["required"] = _op_bool(raw["required"], "required")
            if raw.get("anchor") is not None:
                anch = raw["anchor"]
                if not isinstance(anch, dict):
                    _fail("anchor must be an object {u, v}")
                o["anchor"] = {
                    "u": _finite(anch.get("u", 0.5)),
                    "v": _finite(anch.get("v", 0.5))}
            if raw.get("track_revision") is not None:
                o["track_revision"] = _op_int(
                    raw["track_revision"], "track_revision", 0,
                    1 << 40)
        if name == "tcam.target.weight":
            o["weight"] = _finite(raw.get("weight"))
        if name == "tcam.target.priority":
            o["priority"] = _op_int(raw.get("priority"), "priority",
                                    -(1 << 20), 1 << 20)
        if name == "tcam.target.required":
            o["required"] = _op_bool(raw.get("required"), "required")
        if name == "tcam.target.anchor":
            o["u"] = _finite(raw.get("u"))
            o["v"] = _finite(raw.get("v"))
        return o
    if name == "tcam.preset":
        v = raw.get("preset")
        if v not in TC.COMPOSITION_PRESETS:
            _fail("preset must be one of "
                  + ", ".join(TC.COMPOSITION_PRESETS))
        o["preset"] = v
        return o
    if name == "tcam.anchor":
        o["u"] = _finite(raw.get("u"))
        o["v"] = _finite(raw.get("v"))
        return o
    if name == "tcam.offset":
        for f in ("u", "v", "x", "y"):
            if raw.get(f) is not None:
                o[f] = _finite(raw[f])
        if not o.keys() - {"op"}:
            _fail("tcam.offset requires at least one field")
        return o
    if name == "tcam.headroom":
        v = raw.get("mode")
        if v is not None:
            if v not in TC.HEADROOM_MODES:
                _fail("mode must be one of "
                      + ", ".join(TC.HEADROOM_MODES))
            o["mode"] = v
        if raw.get("fraction") is not None:
            o["fraction"] = _finite(raw["fraction"])
        if not o.keys() - {"op"}:
            _fail("tcam.headroom requires at least one field")
        return o
    if name == "tcam.leadroom":
        v = raw.get("mode")
        if v is not None:
            if v not in TC.LEAD_MODES:
                _fail("mode must be one of "
                      + ", ".join(TC.LEAD_MODES))
            o["mode"] = v
        if raw.get("fraction") is not None:
            o["fraction"] = _finite(raw["fraction"])
        if raw.get("direction") is not None:
            d = raw["direction"]
            if not isinstance(d, (list, tuple)) or len(d) != 2:
                _fail("direction must be [dx, dy]")
            o["direction"] = [_finite(d[0]), _finite(d[1])]
        if not o.keys() - {"op"}:
            _fail("tcam.leadroom requires at least one field")
        return o
    if name == "tcam.safe_margins":
        for f in ("x", "y"):
            if raw.get(f) is not None:
                o[f] = _finite(raw[f])
        if not o.keys() - {"op"}:
            _fail("tcam.safe_margins requires at least one field")
        return o
    if name == "tcam.strength":
        o["strength"] = _finite(raw.get("strength"))
        return o
    if name == "tcam.smooth":
        o["tau_seconds"] = _finite(raw.get("tau_seconds"))
        return o
    if name == "tcam.deadzone":
        for f in ("w", "h"):
            if raw.get(f) is not None:
                o[f] = _finite(raw[f])
        if not o.keys() - {"op"}:
            _fail("tcam.deadzone requires at least one field")
        return o
    if name == "tcam.damping":
        o["damping"] = _finite(raw.get("damping"))
        return o
    if name == "tcam.motion":
        for f in ("max_speed", "max_accel"):
            if f in raw:
                v = raw[f]
                o[f] = None if v is None else _finite(v)
        if not o.keys() - {"op"}:
            _fail("tcam.motion requires at least one field")
        return o
    if name == "tcam.axes":
        v = raw.get("axes")
        if v not in TC.AXES:
            _fail("axes must be one of " + ", ".join(TC.AXES))
        o["axes"] = v
        return o
    if name == "tcam.zoom":
        if raw.get("enabled") is not None:
            o["enabled"] = _op_bool(raw["enabled"], "enabled")
        for f in ("occupancy", "padding", "tau_seconds", "dead_zone"):
            if raw.get(f) is not None:
                o[f] = _finite(raw[f])
        for f in ("min_zoom", "max_zoom", "max_rate", "max_accel"):
            if f in raw:
                v = raw[f]
                o[f] = None if v is None else _finite(v)
        if not o.keys() - {"op"}:
            _fail("tcam.zoom requires at least one field")
        return o
    if name == "tcam.confidence":
        o["min"] = _finite(raw.get("min"))
        return o
    if name == "tcam.loss":
        v = raw.get("policy")
        if v is not None:
            if v not in TC.LOSS_POLICIES:
                _fail("policy must be one of "
                      + ", ".join(TC.LOSS_POLICIES))
            o["policy"] = v
        if "hold_max_frames" in raw:
            v = raw["hold_max_frames"]
            o["hold_max_frames"] = None if v is None else _op_int(
                v, "hold_max_frames", 1, TC.MAX_HOLD_FRAMES)
        if raw.get("reacquire_frames") is not None:
            o["reacquire_frames"] = _op_int(
                raw["reacquire_frames"], "reacquire_frames", 0,
                TC.MAX_REACQUIRE_FRAMES)
        if raw.get("min_valid_targets") is not None:
            o["min_valid_targets"] = _op_int(
                raw["min_valid_targets"], "min_valid_targets", 0,
                TC.TRACK_MAX_TARGETS)
        if not o.keys() - {"op"}:
            _fail("tcam.loss requires at least one field")
        return o
    if name == "tcam.revision_policy":
        v = raw.get("policy")
        if v not in TC.REVISION_POLICIES:
            _fail("policy must be one of "
                  + ", ".join(TC.REVISION_POLICIES))
        o["policy"] = v
        return o
    if name == "tcam.window":
        for f in ("from_frame", "to_frame"):
            if f in raw:
                v = raw[f]
                o[f] = None if v is None else _op_int(v, f, 0,
                                                    1 << 40)
        if not o.keys() - {"op"}:
            _fail("tcam.window requires at least one field")
        return o
    if name == "tcam.override":
        for f in ("enabled", "contribution_enabled"):
            if raw.get(f) is not None:
                o[f] = _op_bool(raw[f], f)
        for f in ("dx", "dy", "zoom_scale"):
            if raw.get(f) is not None:
                o[f] = _finite(raw[f])
        if not o.keys() - {"op"}:
            _fail("tcam.override requires at least one field")
        return o
    if name == "tcam.reset":
        if raw.get("keep_targets") is not None:
            o["keep_targets"] = _op_bool(raw["keep_targets"],
                                         "keep_targets")
        return o
    return o


def _target_idx(spec: dict, track_id: str) -> int:
    for i, t in enumerate(spec["targets"]):
        if t["track_id"] == track_id:
            return i
    _fail(f"no tracking-camera target for track '{track_id}'")
    raise AssertionError


def _stage_binding_op(session: Session, spec: dict, staged: dict,
                      o: dict) -> dict:
    name = o["op"]
    comp = spec["composition"]
    sm = spec["smoothing"]
    zm = spec["zoom"]
    loss = spec["loss"]
    if name == "tcam.enable":
        staged["enabled"] = True
        return {"op": name, "action": "enable"}
    if name == "tcam.disable":
        staged["enabled"] = False
        return {"op": name, "action": "disable"}
    if name == "tcam.targets":
        spec["targets"] = o["targets"]
        return {"op": name, "action": "set_targets",
                "count": len(o["targets"] or [])}
    if name == "tcam.target.add":
        before = list(spec["targets"])
        t = {"track_id": o["track_id"],
             "clip_id": o.get("clip_id"),
             "weight": o.get("weight", 1.0),
             "priority": o.get("priority", 0),
             "required": o.get("required", True),
             "anchor": o.get("anchor") or {"u": 0.5, "v": 0.5},
             "track_revision": o.get("track_revision")}
        spec["targets"] = before + [t]
        return {"op": name, "action": "target_add",
                "track_id": o["track_id"]}
    if name == "tcam.target.remove":
        i = _target_idx(spec, o["track_id"])
        spec["targets"].pop(i)
        return {"op": name, "action": "target_remove",
                "track_id": o["track_id"]}
    if name == "tcam.target.weight":
        i = _target_idx(spec, o["track_id"])
        before = spec["targets"][i]["weight"]
        spec["targets"][i]["weight"] = o["weight"]
        return {"op": name, "action": "target_weight",
                "before": before, "after": o["weight"]}
    if name == "tcam.target.priority":
        i = _target_idx(spec, o["track_id"])
        before = spec["targets"][i]["priority"]
        spec["targets"][i]["priority"] = o["priority"]
        return {"op": name, "action": "target_priority",
                "before": before, "after": o["priority"]}
    if name == "tcam.target.required":
        i = _target_idx(spec, o["track_id"])
        before = spec["targets"][i]["required"]
        spec["targets"][i]["required"] = o["required"]
        return {"op": name, "action": "target_required",
                "before": before, "after": o["required"]}
    if name == "tcam.target.anchor":
        i = _target_idx(spec, o["track_id"])
        before = dict(spec["targets"][i]["anchor"])
        spec["targets"][i]["anchor"] = {"u": o["u"], "v": o["v"]}
        return {"op": name, "action": "target_anchor",
                "before": before, "after": {"u": o["u"], "v": o["v"]}}
    if name == "tcam.target.repin":
        i = _target_idx(spec, o["track_id"])
        trow = session.execute(
            select(TrackingTrack).where(
                TrackingTrack.id == o["track_id"])
        ).scalar_one_or_none()
        if trow is None:
            _fail(f"track '{o['track_id']}' not found")
        before = spec["targets"][i]["track_revision"]
        spec["targets"][i]["track_revision"] = trow.revision
        return {"op": name, "action": "target_repin",
                "before": before, "after": trow.revision}
    if name == "tcam.preset":
        before = comp["preset"]
        comp["preset"] = o["preset"]
        return {"op": name, "action": "preset",
                "before": before, "after": o["preset"]}
    if name == "tcam.anchor":
        before = {"u": comp["anchor_u"], "v": comp["anchor_v"]}
        comp["anchor_u"], comp["anchor_v"] = o["u"], o["v"]
        comp["preset"] = "custom"
        return {"op": name, "action": "anchor",
                "before": before,
                "after": {"u": o["u"], "v": o["v"]}}
    if name == "tcam.offset":
        before = {"offset_u": comp["offset_u"],
                  "offset_v": comp["offset_v"],
                  "offset_x": comp["offset_x"],
                  "offset_y": comp["offset_y"]}
        for f in ("u", "v", "x", "y"):
            if f in o:
                comp[f"offset_{f}"] = o[f]
        return {"op": name, "action": "offset", "before": before,
                "after": {k: comp[k] for k in
                          ("offset_u", "offset_v",
                           "offset_x", "offset_y")}}
    if name == "tcam.headroom":
        before = dict(comp["headroom"])
        comp["headroom"].update({k: v for k, v in o.items()
                                 if k != "op"})
        return {"op": name, "action": "headroom", "before": before,
                "after": dict(comp["headroom"])}
    if name == "tcam.leadroom":
        before = dict(comp["lead_room"])
        comp["lead_room"].update({k: v for k, v in o.items()
                                  if k != "op"})
        return {"op": name, "action": "leadroom", "before": before,
                "after": dict(comp["lead_room"])}
    if name == "tcam.safe_margins":
        before = {"x": comp["safe_margin_x"],
                  "y": comp["safe_margin_y"]}
        if "x" in o:
            comp["safe_margin_x"] = o["x"]
        if "y" in o:
            comp["safe_margin_y"] = o["y"]
        return {"op": name, "action": "safe_margins",
                "before": before,
                "after": {"x": comp["safe_margin_x"],
                          "y": comp["safe_margin_y"]}}
    if name == "tcam.strength":
        before = comp["strength"]
        comp["strength"] = o["strength"]
        return {"op": name, "action": "strength",
                "before": before, "after": o["strength"]}
    if name == "tcam.smooth":
        before = sm["tau_seconds"]
        sm["tau_seconds"] = o["tau_seconds"]
        return {"op": name, "action": "smooth",
                "before": before, "after": o["tau_seconds"]}
    if name == "tcam.deadzone":
        before = {"w": sm["dead_zone_w"], "h": sm["dead_zone_h"]}
        if "w" in o:
            sm["dead_zone_w"] = o["w"]
        if "h" in o:
            sm["dead_zone_h"] = o["h"]
        return {"op": name, "action": "deadzone", "before": before,
                "after": {"w": sm["dead_zone_w"],
                          "h": sm["dead_zone_h"]}}
    if name == "tcam.damping":
        before = sm["damping"]
        sm["damping"] = o["damping"]
        return {"op": name, "action": "damping",
                "before": before, "after": o["damping"]}
    if name == "tcam.motion":
        before = {"max_speed": sm["max_speed"],
                  "max_accel": sm["max_accel"]}
        for f in ("max_speed", "max_accel"):
            if f in o:
                sm[f] = o[f]
        return {"op": name, "action": "motion", "before": before,
                "after": {"max_speed": sm["max_speed"],
                          "max_accel": sm["max_accel"]}}
    if name == "tcam.axes":
        before = sm["axes"]
        sm["axes"] = o["axes"]
        return {"op": name, "action": "axes",
                "before": before, "after": o["axes"]}
    if name == "tcam.zoom":
        before = dict(zm)
        zm.update({k: v for k, v in o.items() if k != "op"})
        return {"op": name, "action": "zoom", "before": before,
                "after": dict(zm)}
    if name == "tcam.confidence":
        before = spec["confidence"]["min"]
        spec["confidence"]["min"] = o["min"]
        return {"op": name, "action": "confidence",
                "before": before, "after": o["min"]}
    if name == "tcam.loss":
        before = dict(loss)
        loss.update({k: v for k, v in o.items() if k != "op"})
        return {"op": name, "action": "loss", "before": before,
                "after": dict(loss)}
    if name == "tcam.revision_policy":
        before = loss["revision_policy"]
        loss["revision_policy"] = o["policy"]
        return {"op": name, "action": "revision_policy",
                "before": before, "after": o["policy"]}
    if name == "tcam.window":
        before = dict(spec["window"])
        for f in ("from_frame", "to_frame"):
            if f in o:
                spec["window"][f] = o[f]
        return {"op": name, "action": "window", "before": before,
                "after": dict(spec["window"])}
    if name == "tcam.override":
        before = dict(spec["override"])
        spec["override"].update({k: v for k, v in o.items()
                                 if k != "op"})
        return {"op": name, "action": "override", "before": before,
                "after": dict(spec["override"])}
    if name == "tcam.reset":
        keep = spec["targets"] if o.get("keep_targets") else []
        reset = TC.empty_spec()
        reset["targets"] = keep
        spec.clear()
        spec.update(reset)
        return {"op": name, "action": "reset",
                "keep_targets": bool(o.get("keep_targets"))}
    _fail(f"unhandled tracking-camera op '{name}'")


def plan_binding_ops(session: Session, row: TrackingCameraBinding,
                     ops: list) -> dict:
    """Stage normalized binding ops against one row — the proposed
    spec + effects; nothing persists."""
    if not isinstance(ops, list) or not ops:
        _fail("operations must be a non-empty list")
    if len(ops) > BATCH_MAX_OPS:
        _fail(f"at most {BATCH_MAX_OPS} tracking-camera operations "
              f"per batch (got {len(ops)})")
    spec = copy.deepcopy(binding_spec(row))
    staged = {"enabled": bool(row.enabled)}
    effects = []
    for idx, raw in enumerate(ops):
        o = _normalize_binding_op(raw, idx)
        effects.append(_stage_binding_op(session, spec, staged, o))
    try:
        specd = TC.validate_spec(spec)
    except TC.TrackCameraError as exc:
        _fail(str(exc))
    _check_target_refs(session, row.project_id, specd)
    _check_enable_exclusive(session, row.camera_id,
                            staged["enabled"])
    return {"state": specd, "enabled": staged["enabled"],
            "effects": effects}


def commit_binding_ops(session: Session, row: TrackingCameraBinding,
                       ops: list, *, command_id: str | None,
                       summary: str) -> list[dict]:
    """Validate, stage and persist binding ops in the caller's
    transaction, then bump the binding revision once."""
    plan = plan_binding_ops(session, row, ops)
    row.spec_json = _spec_text(plan["state"])
    row.enabled = plan["enabled"]
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_binding_revision(session, row, command_id=command_id,
                            summary=summary)
    return plan["effects"]


# ── observation resolution (the store-side canonical resolver) ─────
#
# resolve_obs_target maps a declared target to its comp-space
# observation state at one timeline frame — the SAME authority the
# render mirror reproduces over the pinned document:
#   clip association (declared override or the track's bound clip)
#   → clip on this timeline + visible lane + frame inside occupancy
#   → exact source frame (tracking.clip_source_frame — Fraction math)
#   → tracking.eval_observation (authoritative/derived, never
#     fabricated)
#   → eligibility (observation_state: kind + visibility + confidence
#     + revision pin)
#   → source-pixel geometry through the clip's evaluated transform
#     chain (fit → transform_matrix + spatial effect → comp space)

def _clip_ref(c) -> dict:
    return {"start_frames": c.start_frames, "in_frame": c.in_frame,
            "out_frame": c.out_frame, "src_fps_num": c.src_fps_num,
            "src_fps_den": c.src_fps_den}


def _track_visibility(session: Session, tl) -> dict[str, bool]:
    from app.domain import timeline as tld
    return {t.id: bool(t.visible) and t.kind != "audio"
            for t in tld.list_tracks(session, tl.id)}


def resolve_obs_target(session: Session, tl, clip_map: dict,
                       track_vis: dict[str, bool],
                       track_rows: dict, track_docs: dict,
                       target: dict, tl_frame: int,
                       comp_w: float, comp_h: float, tl_fps,
                       conf_min: float) -> dict:
    """Canonical observation resolution — committed tracking data
    only, no visual inference, no mutation."""
    from app.domain import anim_render, animation as A, spatial as S, \
        spatial_store
    tid = target["track_id"]
    trow = track_rows.get(tid)
    tdoc = track_docs.get(tid)
    if trow is None or tdoc is None:
        return {"valid": False, "state": "missing",
                "reason": "track not found in this project",
                "confidence": None, "kind": None, "src_frame": None,
                "x": None, "y": None, "bounds": None}
    clip_id = target.get("clip_id") or tdoc.get("clip_id")
    clip = clip_map.get(clip_id)
    if clip is None or clip.timeline_id != tl.id \
            or clip.project_id != tl.project_id:
        return {"valid": False, "state": "out_of_range",
                "reason": "bound clip unavailable on this timeline",
                "confidence": None, "kind": None, "src_frame": None,
                "x": None, "y": None, "bounds": None}
    if not track_vis.get(clip.track_id or "", False):
        return {"valid": False, "state": "out_of_range",
                "reason": "bound clip's lane is hidden",
                "confidence": None, "kind": None, "src_frame": None,
                "x": None, "y": None, "bounds": None}
    src_frame = T.clip_source_frame(_clip_ref(clip), tl_frame, tl_fps)
    if src_frame is None:
        return {"valid": False, "state": "out_of_range",
                "reason": "timeline frame outside clip occupancy",
                "confidence": None, "kind": None, "src_frame": None,
                "x": None, "y": None, "bounds": None}
    obs = T.eval_observation(tdoc, src_frame)
    st = TC.observation_state(
        obs, conf_min=conf_min,
        pinned_revision=target.get("track_revision"),
        current_revision=trow.revision)
    if not st["valid"]:
        st.update({"reason": f"observation {st['state']} at source "
                           f"frame {src_frame}",
                   "src_frame": src_frame, "x": None, "y": None,
                   "bounds": None})
        return st
    geom = {"point": obs["point"]} if obs.get("point") is not None \
        else {"rect": obs["rect"]} if obs.get("rect") is not None \
        else None
    if geom is None:
        return {"valid": False, "state": st["state"],
                "reason": "eligible observation carries no geometry",
                "confidence": st["confidence"], "kind": st["kind"],
                "src_frame": src_frame, "x": None, "y": None,
                "bounds": None}
    # ── source-pixel → comp-space mapping ─────────────────────────
    # The clip's evaluated transform chain (identical math the
    # compositor + follow resolver use): fit the source into comp,
    # build the transform matrix over fitted pixels, add the
    # letterbox offset. Observation coordinates scale source→fitted
    # first (uniform aspect-preserving scale).
    cf = tl_frame - clip.start_frames
    params = anim_store.eval_clip_transform(session, clip, tl_fps, cf)
    eff = spatial_store.eval_clip_spatial(session, clip, tl_fps, cf)
    if eff is not None:
        params = S.apply_spatial(params, eff)
    src_w = int((tdoc["source"] or {}).get("width") or 0)
    src_h = int((tdoc["source"] or {}).get("height") or 0)
    if src_w <= 0 or src_h <= 0:
        ver = session.get(AssetVersion, clip.source_version_id)
        probe = ((ver.media_json or {}).get("probe") or {}) \
            if ver is not None else {}
        src_w = int(probe.get("width") or 0)
        src_h = int(probe.get("height") or 0)
    if src_w <= 0 or src_h <= 0:
        return {"valid": False, "state": st["state"],
                "reason": "source geometry unmeasurable — mapping "
                          "refuses closed",
                "confidence": st["confidence"], "kind": st["kind"],
                "src_frame": src_frame, "x": None, "y": None,
                "bounds": None}
    fw, fh = anim_render.fit_dims(src_w, src_h, int(comp_w),
                                  int(comp_h))
    scale = fw / src_w            # aspect-preserved fit → uniform
    bx, by = (comp_w - fw) / 2.0, (comp_h - fh) / 2.0
    m = A.transform_matrix(params, fw, fh)

    def _map(x: float, y: float) -> tuple[float, float]:
        px, py = A.apply_matrix(m, x * scale, y * scale)
        return (px + bx, py + by)

    bounds = None
    if "rect" in geom:
        r = geom["rect"]
        pts = [_map(r[0], r[1]), _map(r[0] + r[2], r[1]),
               _map(r[0] + r[2], r[1] + r[3]), _map(r[0], r[1] + r[3])]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        bounds = (min(xs), min(ys), max(xs), max(ys))
        pos = _map(r[0] + r[2] / 2.0, r[1] + r[3] / 2.0)
    else:
        pos = _map(geom["point"][0], geom["point"][1])
    return {"valid": True, "state": st["state"],
            "confidence": st["confidence"], "kind": st["kind"],
            "src_frame": src_frame, "reason": None,
            "x": pos[0], "y": pos[1], "bounds": bounds}


def make_obs_resolver(session: Session, tl, *, conf_min: float,
                      comp_w: float, comp_h: float, tl_fps):
    """Bind the evaluation-time closure: clip index + lane visibility
    + track rows/docs precomputed once per call (bounded scans)."""
    from app.domain import timeline as tld
    clip_map = {c.id: c for c in tld.list_clips(session, tl.id)}
    track_vis = _track_visibility(session, tl)
    rows = session.execute(
        select(TrackingTrack).where(
            TrackingTrack.project_id == tl.project_id)
    ).scalars().all()
    track_rows = {r.id: r for r in rows}
    track_docs = {r.id: tracking_store.track_doc(session, r)
                  for r in rows}
    return functools.partial(
        resolve_obs_target, session, tl, clip_map, track_vis,
        track_rows, track_docs, comp_w=comp_w, comp_h=comp_h,
        tl_fps=tl_fps, conf_min=conf_min)


def clip_camera_trackcamera(session: Session, camera_id: str | None
                            ) -> dict | None:
    """The persisted binding bound to a camera — {id, camera_id,
    timeline_id, enabled, spec, revision} or None. Serialized inside
    the clip's resolved camera state (the EDL carries the committed
    state; disabled is inert)."""
    if not camera_id:
        return None
    row = _binding_for_camera(session, camera_id)
    if row is None:
        return None
    return {"id": row.id, "camera_id": row.camera_id,
            "timeline_id": row.timeline_id,
            "enabled": bool(row.enabled),
            "spec": binding_spec(row), "revision": row.revision}


def binding_track_docs(session: Session, project_id: str,
                       spec: dict) -> dict:
    """The resolved atomic-track/v1 docs an ENABLED binding
    references — the immutable-pin source for export (same class as
    mask_tracks)."""
    out: dict[str, Any] = {}
    for t in spec.get("targets") or []:
        tid = t.get("track_id")
        if not tid or tid in out:
            continue
        trow = session.execute(
            select(TrackingTrack).where(
                TrackingTrack.id == tid,
                TrackingTrack.project_id == project_id)
        ).scalar_one_or_none()
        if trow is None:
            continue  # unresolvable reference — evaluates as
            # track-unavailable (declared state, not silent)
        out[tid] = tracking_store.track_doc(session, trow)
    return out
