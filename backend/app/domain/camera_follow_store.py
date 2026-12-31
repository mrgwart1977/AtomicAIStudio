"""AVEP-3-I4 — durable camera-follow persistence and the governed
camerafollow.* op surface.

``camera_follows`` rows are the physical representation of the
``camerafollow/v1`` contract (``app.domain.camera_follow``): one row
binds one camera to one versioned follow configuration — stable
identity, own revision counter + ``entity_revisions`` trail. The
camera_id is UNIQUE + RESTRICT: a follow is never silently rebound
and a followed camera can never be deleted out from under its
configuration.

Targets are authored timeline clips (project-scoped identities inside
the spec document, NOT foreign keys): a target on another timeline is
deterministically unavailable at evaluation — never silently
reassigned; a deleted target resolves through the configured fallback
policy. Follows are project entities like cameras: they do NOT ride
the timeline snapshot/undo stack.

Write path: entity commands (``camerafollow.*``) bump the follow's own
revision + ``entity_revisions`` trail — the same
preview→approval→commit semantics as every governed mutation.
"""
from __future__ import annotations

import copy
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    AssetVersion,
    Camera,
    CameraFollow,
    EntityRevision,
    TimelineClip,
    new_id,
    utcnow,
)
from app.domain import anim_store
from app.domain import camera_follow as F
from app.domain.timeline import TimelineError

PERSIST_VERSION = 1

# Same project-entity library bound as the camera/path libraries.
MAX_FOLLOWS_PER_PROJECT = 64
SPEC_MAX_BYTES = F.FOLLOW_MAX_SPEC_BYTES
BATCH_MAX_OPS = 64


class FollowStoreError(TimelineError):
    """Persistence-boundary violation — same 422 surface as
    TimelineError/CameraStoreError."""


def _fail(msg: str) -> None:
    raise FollowStoreError(msg)


def _op_str(v: Any, name: str) -> str:
    return anim_store._op_str(v, name)


def _op_int(v: Any, name: str, lo: int, hi: int) -> int:
    return anim_store._op_int(v, name, lo, hi)


def _finite(v: Any) -> float:
    return anim_store._finite(v)


# ── rows ↔ contract ─────────────────────────────────────────────────

def _follow_row(session: Session, project_id: str, follow_id: str
                ) -> CameraFollow:
    row = session.execute(
        select(CameraFollow).where(
            CameraFollow.id == (follow_id or ""),
            CameraFollow.project_id == project_id)).scalar_one_or_none()
    if row is None:
        raise KeyError(f"camera follow '{follow_id}' not found")
    return row


def _follow_for_camera(session: Session, camera_id: str
                       ) -> CameraFollow | None:
    return session.execute(
        select(CameraFollow).where(
            CameraFollow.camera_id == camera_id)).scalar_one_or_none()


def follow_spec(row: CameraFollow) -> dict:
    """Validated spec for one row — decode + full contract check."""
    try:
        raw = json.loads(row.spec_json or "{}")
    except (TypeError, ValueError) as exc:
        _fail(f"camera follow {row.id}: malformed spec_json ({exc})")
    try:
        return F.validate_spec(raw)
    except F.FollowError as exc:
        _fail(f"camera follow {row.id}: {exc}")


def follow_state(row: CameraFollow) -> dict:
    return {"id": row.id, "camera_id": row.camera_id,
            "contract": row.contract, "enabled": bool(row.enabled),
            "spec": follow_spec(row), "revision": row.revision,
            "created_at": str(row.created_at),
            "updated_at": str(row.updated_at)}


def list_follows(session: Session, project_id: str) -> list[dict]:
    rows = session.execute(
        select(CameraFollow).where(CameraFollow.project_id == project_id)
        .order_by(CameraFollow.id)).scalars().all()
    return [follow_state(r) for r in rows]


def _spec_text(spec: dict) -> str:
    text = F.canonical_spec_json(spec)
    if len(text.encode("utf-8")) > SPEC_MAX_BYTES:
        _fail(f"follow spec exceeds {SPEC_MAX_BYTES} bytes")
    return text


def _write_follow_revision(session: Session, row: CameraFollow, *,
                           command_id: str | None = None,
                           summary: str = "") -> None:
    session.add(EntityRevision(
        entity_type="camera_follow", entity_id=row.id,
        project_id=row.project_id, revision=row.revision,
        snapshot_json=follow_state(row), summary=summary,
        command_id=command_id))


def _check_target_clips(session: Session, project_id: str,
                        spec: dict) -> None:
    """Every target clip must exist in THIS project (cross-owner refs
    refuse — never silently dropped). Timeline placement is an
    evaluation property, not a referential one."""
    for t in spec["targets"]:
        row = session.execute(
            select(TimelineClip.id).where(
                TimelineClip.id == t["clip_id"],
                TimelineClip.project_id == project_id)
        ).scalar_one_or_none()
        if row is None:
            _fail(f"follow target clip '{t['clip_id']}' not found in "
                  "this project")


def create_follow(session: Session, project_id: str, camera: Camera, *,
                  spec: Any = None, enabled: bool = False,
                  command_id: str | None = None,
                  summary: str = "") -> CameraFollow:
    """Bind a fresh follow configuration to a camera — created
    DISABLED by default (governed enable is a separate op, matching
    the spatialbind convention)."""
    if not isinstance(enabled, bool):
        _fail("enabled must be a boolean")
    if _follow_for_camera(session, camera.id) is not None:
        _fail(f"camera '{camera.id}' already has a follow "
              "configuration")
    # AVEP-4-I3 — mutual exclusion with an enabled tracking-camera
    # binding: only one automatic camera-motion contribution may
    # compose on a camera.
    if enabled:
        from app.domain import track_camera_store as tcs
        if tcs.follow_conflicts_enable(session, camera.id):
            _fail(f"camera '{camera.id}' has an enabled "
                  "tracking-camera binding — disable it before "
                  "enabling a camera follow (one automatic "
                  "camera-motion contribution per camera)")
    try:
        specd = F.empty_spec() if spec is None else F.validate_spec(spec)
    except F.FollowError as exc:
        _fail(str(exc))
    _check_target_clips(session, project_id, specd)
    n = session.execute(
        select(CameraFollow).where(
            CameraFollow.project_id == project_id)).scalars().all()
    if len(n) >= MAX_FOLLOWS_PER_PROJECT:
        _fail(f"at most {MAX_FOLLOWS_PER_PROJECT} follow "
              "configurations per project")
    row = CameraFollow(project_id=project_id, camera_id=camera.id,
                       contract=F.CONTRACT, enabled=enabled,
                       spec_json=_spec_text(specd))
    session.add(row)
    session.flush()
    _write_follow_revision(session, row, command_id=command_id,
                           summary=summary or "Created camera follow")
    return row


def update_follow(session: Session, row: CameraFollow, *,
                  spec: Any = None, enabled: bool | None = None,
                  command_id: str | None = None,
                  summary: str = "") -> CameraFollow:
    if spec is not None:
        try:
            specd = F.validate_spec(spec)
        except F.FollowError as exc:
            _fail(str(exc))
        _check_target_clips(session, row.project_id, specd)
        row.spec_json = _spec_text(specd)
    if enabled is not None:
        if not isinstance(enabled, bool):
            _fail("enabled must be a boolean")
        # AVEP-4-I3 — mutual exclusion with an enabled tracking-
        # camera binding on this camera.
        if enabled:
            from app.domain import track_camera_store as tcs
            if tcs.follow_conflicts_enable(session, row.camera_id):
                _fail(f"camera '{row.camera_id}' has an enabled "
                      "tracking-camera binding — disable it before "
                      "enabling a camera follow (one automatic "
                      "camera-motion contribution per camera)")
        row.enabled = enabled
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_follow_revision(session, row, command_id=command_id,
                           summary=summary or "Updated camera follow")
    return row


def delete_follow(session: Session, row: CameraFollow) -> None:
    session.delete(row)
    session.flush()


def delete_camera_follows(session: Session, camera_id: str) -> int:
    """Referential check for camera delete — RESTRICT semantics made
    graceful: a followed camera refuses deletion until the follow is
    deleted first (never silently dropped)."""
    rows = session.execute(
        select(CameraFollow).where(
            CameraFollow.camera_id == camera_id)).scalars().all()
    return len(rows)


def copy_project_follows(session: Session, src_project_id: str,
                         dst_project_id: str,
                         camera_idmap: dict[str, str],
                         clip_idmap: dict[str, str],
                         path_idmap: dict[str, str]) -> None:
    """Project duplication — every follow copies under its copied
    camera; target clip ids and path refs remap through the caller's
    maps (unmapped ids carry over — deterministic, never dropped)."""
    for r in session.execute(
            select(CameraFollow).where(
                CameraFollow.project_id == src_project_id)
    ).scalars().all():
        new_cam = camera_idmap.get(r.camera_id)
        if new_cam is None:
            continue
        spec = follow_spec(r)
        for t in spec["targets"]:
            t["clip_id"] = clip_idmap.get(t["clip_id"], t["clip_id"])
        if spec["path"]["path_id"]:
            spec["path"]["path_id"] = path_idmap.get(
                spec["path"]["path_id"], spec["path"]["path_id"])
        session.add(CameraFollow(
            id=new_id(), project_id=dst_project_id, camera_id=new_cam,
            contract=r.contract, enabled=r.enabled,
            spec_json=F.canonical_spec_json(spec)))
    session.flush()


def delete_project_follows(session: Session, project_id: str) -> None:
    """project.delete pre-cascade — the camera-store convention."""
    for r in session.execute(
            select(CameraFollow).where(
                CameraFollow.project_id == project_id)).scalars().all():
        session.delete(r)
    session.flush()


# ── governed follow operations (UCC surface) ────────────────────────
#
# Ops stage on a copy of the normalized spec — the same
# preview→approval→commit semantics as camera_store.plan_camera_ops.
FOLLOW_OP_NAMES = (
    "fol.enable", "fol.mode", "fol.targets", "fol.target.add",
    "fol.target.remove", "fol.target.weight", "fol.target.anchor",
    "fol.anchor", "fol.offset", "fol.axes", "fol.smooth",
    "fol.temporal", "fol.deadzone", "fol.framing", "fol.path",
    "fol.override", "fol.fallback", "fol.reset")

_FOLLOW_OP_FIELDS: dict[str, frozenset] = {
    "fol.enable": frozenset({"op", "enabled"}),
    "fol.mode": frozenset({"op", "mode"}),
    "fol.targets": frozenset({"op", "targets"}),
    "fol.target.add": frozenset({"op", "clip_id", "weight", "anchor"}),
    "fol.target.remove": frozenset({"op", "clip_id"}),
    "fol.target.weight": frozenset({"op", "clip_id", "weight"}),
    "fol.target.anchor": frozenset({"op", "clip_id", "anchor"}),
    "fol.anchor": frozenset({"op", "u", "v"}),
    "fol.offset": frozenset({"op", "x", "y"}),
    "fol.axes": frozenset({"op", "axes"}),
    "fol.smooth": frozenset({"op", "tau_seconds"}),
    "fol.temporal": frozenset({"op", "lead_frames", "lag_frames"}),
    "fol.deadzone": frozenset({"op", "w", "h"}),
    "fol.framing": frozenset({"op", "adaptive_zoom", "margin",
                              "min_zoom", "max_zoom",
                              "zoom_tau_seconds"}),
    "fol.path": frozenset({"op", "path_id", "mode", "offset_x",
                           "offset_y"}),
    "fol.override": frozenset({"op", "enabled", "dx", "dy",
                               "zoom_scale"}),
    "fol.fallback": frozenset({"op", "fallback"}),
    "fol.reset": frozenset({"op", "keep_targets"}),
}


def _normalize_follow_op(raw: Any, idx: int) -> dict:
    if not isinstance(raw, dict):
        _fail(f"operation {idx} must be an object")
    name = raw.get("op")
    if name not in FOLLOW_OP_NAMES:
        _fail(f"operation {idx}: unknown follow operation '{name}'")
    extra = set(raw) - _FOLLOW_OP_FIELDS[name]
    if extra:
        _fail(f"operation {idx}: unknown field(s) "
              + ", ".join(sorted(extra)))
    o: dict[str, Any] = {"op": name}
    if name == "fol.enable":
        o["enabled"] = anim_store._op_bool(raw.get("enabled"), "enabled")
        return o
    if name == "fol.mode":
        o["mode"] = _op_str(raw.get("mode"), "mode")
        return o
    if name == "fol.targets":
        o["targets"] = raw.get("targets")
        return o  # contract validation inside the staged spec
    if name in ("fol.target.add", "fol.target.remove",
                "fol.target.weight", "fol.target.anchor"):
        o["clip_id"] = _op_str(raw.get("clip_id"), "clip_id")
        if name in ("fol.target.add", "fol.target.weight"):
            o["weight"] = _finite(raw.get("weight", 1.0))
        if name in ("fol.target.add", "fol.target.anchor"):
            v = raw.get("anchor", "center")
            if v not in F.TARGET_ANCHORS:
                _fail("anchor must be one of "
                      + ", ".join(F.TARGET_ANCHORS))
            o["anchor"] = v
        return o
    if name == "fol.anchor":
        o["u"] = _finite(raw.get("u"))
        o["v"] = _finite(raw.get("v"))
        return o
    if name == "fol.offset":
        o["x"] = _finite(raw.get("x"))
        o["y"] = _finite(raw.get("y"))
        return o
    if name == "fol.axes":
        v = raw.get("axes")
        if v not in F.AXES:
            _fail("axes must be one of " + ", ".join(F.AXES))
        o["axes"] = v
        return o
    if name == "fol.smooth":
        o["tau_seconds"] = _finite(raw.get("tau_seconds"))
        return o
    if name == "fol.temporal":
        for f in ("lead_frames", "lag_frames"):
            o[f] = _op_int(raw.get(f), f, 0, F.LEAD_LAG_MAX)
        return o
    if name == "fol.deadzone":
        o["w"] = _finite(raw.get("w"))
        o["h"] = _finite(raw.get("h"))
        return o
    if name == "fol.framing":
        if raw.get("adaptive_zoom") is not None:
            o["adaptive_zoom"] = anim_store._op_bool(
                raw["adaptive_zoom"], "adaptive_zoom")
        for f in ("margin", "zoom_tau_seconds"):
            if raw.get(f) is not None:
                o[f] = _finite(raw[f])
        for f in ("min_zoom", "max_zoom"):
            if f in raw:
                v = raw[f]
                o[f] = None if v is None else _finite(v)
        if not o:
            _fail("fol.framing requires at least one field")
        return o
    if name == "fol.path":
        pid = raw.get("path_id")
        o["path_id"] = (None if pid is None
                        else _op_str(pid, "path_id"))
        if raw.get("mode") is not None:
            if raw["mode"] not in F.PATH_CONSTRAINT_MODES:
                _fail("mode must be one of "
                      + ", ".join(F.PATH_CONSTRAINT_MODES))
            o["mode"] = raw["mode"]
        for f in ("offset_x", "offset_y"):
            if raw.get(f) is not None:
                o[f] = _finite(raw[f])
        return o
    if name == "fol.override":
        if raw.get("enabled") is not None:
            o["enabled"] = anim_store._op_bool(raw["enabled"], "enabled")
        for f in ("dx", "dy", "zoom_scale"):
            if raw.get(f) is not None:
                o[f] = _finite(raw[f])
        if not o:
            _fail("fol.override requires at least one field")
        return o
    if name == "fol.fallback":
        v = raw.get("fallback")
        if v not in F.FALLBACKS:
            _fail("fallback must be one of " + ", ".join(F.FALLBACKS))
        o["fallback"] = v
        return o
    if name == "fol.reset":
        if raw.get("keep_targets") is not None:
            o["keep_targets"] = anim_store._op_bool(
                raw["keep_targets"], "keep_targets")
        return o
    return o


def _stage_follow_op(spec: dict, staged: dict, o: dict) -> dict:
    """Apply one normalized op to the staged spec; ``staged`` carries
    the row-level enabled flag. Returns the audit/effect record."""
    name = o["op"]
    if name == "fol.enable":
        before = staged["enabled"]
        staged["enabled"] = o["enabled"]
        return {"op": name, "action": "enable", "before": before,
                "after": o["enabled"],
                "note": ("committed enabled follow state composes "
                         "camera motion — rendered output stays "
                         "I5-scope refusal"
                         if o["enabled"] else
                         "follow disabled — the camera resolves its "
                         "authored state only")}
    if name == "fol.mode":
        before = spec["mode"]
        spec["mode"] = o["mode"]
        return {"op": name, "action": "mode", "before": before,
                "after": o["mode"]}
    if name == "fol.targets":
        spec["targets"] = o["targets"]
        return {"op": name, "action": "targets",
                "count": (len(o["targets"])
                          if isinstance(o["targets"], list) else 0)}
    if name == "fol.target.add":
        spec["targets"] = spec["targets"] + [
            {"kind": "clip", "clip_id": o["clip_id"],
             "weight": o["weight"],
             "anchor": o.get("anchor", "center")}]
        return {"op": name, "action": "target_add",
                "clip_id": o["clip_id"]}
    if name == "fol.target.remove":
        n0 = len(spec["targets"])
        spec["targets"] = [t for t in spec["targets"]
                           if t["clip_id"] != o["clip_id"]]
        if len(spec["targets"]) == n0:
            _fail(f"target clip '{o['clip_id']}' is not in the "
                  "follow set")
        return {"op": name, "action": "target_remove",
                "clip_id": o["clip_id"]}
    if name in ("fol.target.weight", "fol.target.anchor"):
        for t in spec["targets"]:
            if t["clip_id"] == o["clip_id"]:
                field = ("weight" if name == "fol.target.weight"
                         else "anchor")
                before = t[field]
                t[field] = o[field]
                return {"op": name, "action": "target_edit",
                        "clip_id": o["clip_id"], "field": field,
                        "before": before, "after": o[field]}
        _fail(f"target clip '{o['clip_id']}' is not in the follow set")
    if name == "fol.anchor":
        before = dict(spec["anchor"])
        spec["anchor"] = {"u": o["u"], "v": o["v"]}
        return {"op": name, "action": "anchor", "before": before,
                "after": dict(spec["anchor"])}
    if name == "fol.offset":
        before = dict(spec["offset"])
        spec["offset"] = {"x": o["x"], "y": o["y"]}
        return {"op": name, "action": "offset", "before": before,
                "after": dict(spec["offset"])}
    if name == "fol.axes":
        before = spec["axes"]
        spec["axes"] = o["axes"]
        return {"op": name, "action": "axes", "before": before,
                "after": o["axes"]}
    if name == "fol.smooth":
        before = spec["smoothing"]["tau_seconds"]
        spec["smoothing"] = {"tau_seconds": o["tau_seconds"]}
        return {"op": name, "action": "smooth", "before": before,
                "after": o["tau_seconds"]}
    if name == "fol.temporal":
        before = dict(spec["temporal"])
        spec["temporal"] = {"lead_frames": o["lead_frames"],
                            "lag_frames": o["lag_frames"]}
        return {"op": name, "action": "temporal", "before": before,
                "after": dict(spec["temporal"])}
    if name == "fol.deadzone":
        before = dict(spec["dead_zone"])
        spec["dead_zone"] = {"w": o["w"], "h": o["h"]}
        return {"op": name, "action": "deadzone", "before": before,
                "after": dict(spec["dead_zone"])}
    if name == "fol.framing":
        before = dict(spec["framing"])
        spec["framing"].update(o)
        spec["framing"].pop("op", None)
        return {"op": name, "action": "framing", "before": before,
                "after": dict(spec["framing"])}
    if name == "fol.path":
        before = dict(spec["path"])
        spec["path"] = {"path_id": o["path_id"],
                        "mode": o.get("mode", spec["path"]["mode"]),
                        "offset_x": o.get("offset_x",
                                          spec["path"]["offset_x"]),
                        "offset_y": o.get("offset_y",
                                          spec["path"]["offset_y"])}
        return {"op": name, "action": ("path_bind" if o["path_id"]
                                       else "path_unbind"),
                "before": before, "after": dict(spec["path"])}
    if name == "fol.override":
        before = dict(spec["override"])
        spec["override"].update(o)
        spec["override"].pop("op", None)
        return {"op": name, "action": "override", "before": before,
                "after": dict(spec["override"])}
    if name == "fol.fallback":
        before = spec["fallback"]
        spec["fallback"] = o["fallback"]
        return {"op": name, "action": "fallback", "before": before,
                "after": o["fallback"]}
    if name == "fol.reset":
        keep = spec["targets"] if o.get("keep_targets") else []
        reset = F.empty_spec()
        reset["targets"] = keep
        spec.clear()
        spec.update(reset)
        return {"op": name, "action": "reset",
                "keep_targets": bool(o.get("keep_targets"))}
    _fail(f"unhandled follow op '{name}'")


def plan_follow_ops(session: Session, row: CameraFollow,
                    ops: list) -> dict:
    """Stage normalized follow ops against one row — the proposed spec
    + effects; nothing persists."""
    if not isinstance(ops, list) or not ops:
        _fail("operations must be a non-empty list")
    if len(ops) > BATCH_MAX_OPS:
        _fail(f"at most {BATCH_MAX_OPS} follow operations per batch "
              f"(got {len(ops)})")
    spec = copy.deepcopy(follow_spec(row))
    staged = {"enabled": bool(row.enabled)}
    effects = []
    for idx, raw in enumerate(ops):
        o = _normalize_follow_op(raw, idx)
        effects.append(_stage_follow_op(spec, staged, o))
    try:
        specd = F.validate_spec(spec)
    except F.FollowError as exc:
        _fail(str(exc))
    _check_target_clips(session, row.project_id, specd)
    if specd["path"]["path_id"]:
        from app.db.models import SpatialPath
        prow = session.execute(
            select(SpatialPath).where(
                SpatialPath.id == specd["path"]["path_id"],
                SpatialPath.project_id == row.project_id)
        ).scalar_one_or_none()
        if prow is None:
            _fail(f"spatial path '{specd['path']['path_id']}' not "
                  "found in this project")
    # AVEP-4-I3 — mutual exclusion with an enabled tracking-camera
    # binding on this camera (the staged enable refuses here too).
    if staged["enabled"]:
        from app.domain import track_camera_store as tcs
        if tcs.follow_conflicts_enable(session, row.camera_id):
            _fail(f"camera '{row.camera_id}' has an enabled "
                  "tracking-camera binding — disable it before "
                  "enabling a camera follow (one automatic "
                  "camera-motion contribution per camera)")
    return {"state": specd, "enabled": staged["enabled"],
            "effects": effects}


def commit_follow_ops(session: Session, row: CameraFollow, ops: list, *,
                      command_id: str | None, summary: str
                      ) -> list[dict]:
    """Validate, stage and persist follow ops in the caller's
    transaction, then bump the follow revision once."""
    plan = plan_follow_ops(session, row, ops)
    row.spec_json = _spec_text(plan["state"])
    row.enabled = plan["enabled"]
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_follow_revision(session, row, command_id=command_id,
                           summary=summary)
    return plan["effects"]


# ── resolution + evaluation ─────────────────────────────────────────

def _track_visibility(session: Session, tl) -> dict[str, bool]:
    from app.domain import timeline as tld
    return {t.id: bool(t.visible) and t.kind != "audio"
            for t in tld.list_tracks(session, tl.id)}


def resolve_clip_target(session: Session, tl, clip_map: dict,
                        track_vis: dict[str, bool],
                        clip_id: str, tl_frame: int,
                        comp_w: float, comp_h: float,
                        tl_fps) -> dict:
    """The canonical target resolution for one clip at one timeline
    frame — authored data only, no visual inference:

      • availability: the clip exists, lives on THIS timeline, its
        track is visible, and the frame is inside its occupancy
        [start, start + ceil(extent))
      • position: the clip's evaluated transform anchor in
        composition space — eval_clip_transform params (+ the enabled
        spatial binding's displacement) → the comp-space anchor point
      • bounds: the transformed fitted rect's axis-aligned box

    Returns {"x","y","bounds","available","reason"} — an unavailable
    target is never a valid origin coordinate."""
    from app.domain import anim_render, anim_store, spatial_store
    clip = clip_map.get(clip_id)
    if clip is None or clip.timeline_id != tl.id \
            or clip.project_id != tl.project_id:
        return {"available": False, "reason": "missing_or_foreign",
                "x": None, "y": None, "bounds": None}
    if not track_vis.get(clip.track_id or "", False):
        return {"available": False, "reason": "invisible_track",
                "x": None, "y": None, "bounds": None}
    from app.domain import timeline as tld
    import math
    occ_end = clip.start_frames + math.ceil(
        tld.clip_tl_extent(clip, tl))
    cf = tl_frame - clip.start_frames
    if cf < 0 or tl_frame >= occ_end:
        return {"available": False, "reason": "out_of_range",
                "x": None, "y": None, "bounds": None}
    params = anim_store.eval_clip_transform(session, clip, tl_fps, cf)
    eff = spatial_store.eval_clip_spatial(session, clip, tl_fps, cf)
    if eff is not None:
        from app.domain import spatial as S
        params = S.apply_spatial(params, eff)
    ver = session.get(AssetVersion, clip.source_version_id)
    probe = ((ver.media_json or {}).get("probe") or {}) \
        if ver is not None else {}
    src_w = int(probe.get("width") or 0)
    src_h = int(probe.get("height") or 0)
    if src_w <= 0 or src_h <= 0:
        # No measurable source geometry → the anchor point still
        # resolves (comp-space transform math); bounds are honest-null.
        fw = fh = 0
    else:
        fw, fh = anim_render.fit_dims(src_w, src_h,
                                      int(comp_w), int(comp_h))
    bx, by = (comp_w - fw) / 2.0, (comp_h - fh) / 2.0
    from app.domain import animation as A
    m = A.transform_matrix(params, fw, fh)
    ax_ = params["anchor_x"] * fw
    ay_ = params["anchor_y"] * fh
    px, py = A.apply_matrix(m, ax_, ay_)
    pos = (px + bx, py + by)
    bounds = None
    if fw > 0 and fh > 0:
        pts = [A.apply_matrix(m, cx_, cy_)
               for cx_, cy_ in ((0, 0), (fw, 0), (fw, fh), (0, fh))]
        xs = [p[0] + bx for p in pts]
        ys = [p[1] + by for p in pts]
        bounds = (min(xs), min(ys), max(xs), max(ys))
    return {"available": True, "reason": None,
            "x": pos[0], "y": pos[1], "bounds": bounds}


def make_target_resolver(session: Session, tl, comp_w: float,
                         comp_h: float, tl_fps):
    """Bind the evaluation-time closure: clip index + track
    visibility precomputed once per call (bounded — one clip scan)."""
    from app.domain import timeline as tld
    clip_map = {c.id: c for c in tld.list_clips(session, tl.id)}
    track_vis = _track_visibility(session, tl)
    import functools
    return functools.partial(resolve_clip_target, session, tl,
                             clip_map, track_vis,
                             comp_w=comp_w, comp_h=comp_h,
                             tl_fps=tl_fps)


def clip_camera_follow(session: Session, camera_id: str | None) -> dict | None:
    """The persisted follow bound to a camera — {id, enabled, spec,
    revision} or None. Serialized inside the clip's resolved camera
    state (the EDL carries the committed state; disabled is inert)."""
    if not camera_id:
        return None
    row = _follow_for_camera(session, camera_id)
    if row is None:
        return None
    return {"id": row.id, "enabled": bool(row.enabled),
            "spec": follow_spec(row), "revision": row.revision}
