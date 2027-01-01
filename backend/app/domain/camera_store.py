"""AVEP-3-I3 — durable camera persistence, shot activation and the
governed camera-op surface.

``cameras`` rows are the physical representation of the ``cameraspec/v1``
contract (``app.domain.camera``): spec state rides ``spec_json`` as
canonical JSON and is validated end-to-end at this boundary — malformed
or out-of-bounds state is refused, never silently normalized.

``camera_assignments`` rows are timeline-scoped shot activations:
(timeline, shot) → camera, plus the single NULL-shot row that is the
timeline-wide fallback. They ride the timeline snapshot/undo stack
exactly like crossfades — stable identities, identity-preserving
restore — and are copied by project/timeline duplication.

Write path: entity commands (``camera.*``) bump the camera's own
revision + ``entity_revisions`` trail; assignment commands
(``timeline.camera.*``) push ONE coherent timeline revision via
``tld._touch`` — the same preview→approval→commit semantics as every
other governed mutation.
"""
from __future__ import annotations

import copy
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Camera,
    CameraAssignment,
    EntityRevision,
    Shot,
    SpatialPath,
    Timeline,
    TimelineClip,
    new_id,
    utcnow,
)
from app.domain import anim_store
from app.domain import animation as A
from app.domain import camera as C
from app.domain import spatial as S
from app.domain.timeline import TimelineError

PERSIST_VERSION = 1

# The camera library is bounded per project — parity with the spatial
# path library (an explicit finite bound, not a UI cap).
MAX_CAMERAS_PER_PROJECT = S.MAX_PATHS_PER_PROJECT
MAX_CAMERA_NAME = S.MAX_NAME
SPEC_MAX_BYTES = S.GEOMETRY_MAX_BYTES

BATCH_MAX_OPS = 64


class CameraStoreError(TimelineError):
    """Persistence-boundary violation — same 422 surface as
    TimelineError/SpatialStoreError."""


def _fail(msg: str) -> None:
    raise CameraStoreError(msg)


def _op_str(v: Any, name: str) -> str:
    return anim_store._op_str(v, name)


def _op_int(v: Any, name: str, lo: int, hi: int) -> int:
    return anim_store._op_int(v, name, lo, hi)


def _finite(v: Any) -> float:
    return anim_store._finite(v)


# ── rows ↔ contract ─────────────────────────────────────────────────

def _camera_row(session: Session, project_id: str, camera_id: str
                ) -> Camera:
    row = session.execute(
        select(Camera).where(
            Camera.id == (camera_id or ""),
            Camera.project_id == project_id)).scalar_one_or_none()
    if row is None:
        raise KeyError(f"camera '{camera_id}' not found")
    return row


def camera_spec(row: Camera) -> dict:
    """Validated spec for one row — decode + full contract check."""
    try:
        raw = json.loads(row.spec_json or "{}")
    except (TypeError, ValueError) as exc:
        _fail(f"camera {row.id}: malformed spec_json ({exc})")
    try:
        return C.validate_spec(raw)
    except C.CameraError as exc:
        _fail(f"camera {row.id}: {exc}")


def camera_state(row: Camera) -> dict:
    return {"id": row.id, "name": row.name, "contract": row.contract,
            "enabled": bool(row.enabled), "spec": camera_spec(row),
            "revision": row.revision,
            "created_at": str(row.created_at),
            "updated_at": str(row.updated_at)}


def list_cameras(session: Session, project_id: str) -> list[dict]:
    rows = session.execute(
        select(Camera).where(Camera.project_id == project_id)
        .order_by(Camera.name, Camera.id)).scalars().all()
    return [camera_state(r) for r in rows]


def _spec_text(spec: dict) -> str:
    _stamp_spec_key_ids(spec)
    text = C.canonical_spec_json(spec)
    if len(text.encode("utf-8")) > SPEC_MAX_BYTES:
        _fail(f"camera spec exceeds {SPEC_MAX_BYTES} bytes")
    return text


def _write_camera_revision(session: Session, row: Camera, *,
                           command_id: str | None = None,
                           summary: str = "") -> None:
    session.add(EntityRevision(
        entity_type="camera", entity_id=row.id,
        project_id=row.project_id, revision=row.revision,
        snapshot_json=camera_state(row), summary=summary,
        command_id=command_id))


def create_camera(session: Session, project_id: str, name: str, *,
                  spec: Any = None, enabled: bool = True,
                  command_id: str | None = None,
                  summary: str = "") -> Camera:
    name = (name or "").strip()
    if not name or len(name) > MAX_CAMERA_NAME:
        _fail(f"camera name is required (≤ {MAX_CAMERA_NAME} chars)")
    if not isinstance(enabled, bool):
        _fail("enabled must be a boolean")
    try:
        specd = (C.empty_spec() if spec is None
                 else C.validate_spec(spec))
    except C.CameraError as exc:
        _fail(str(exc))
    n = session.execute(
        select(Camera).where(
            Camera.project_id == project_id)).scalars().all()
    if len(n) >= MAX_CAMERAS_PER_PROJECT:
        _fail(f"at most {MAX_CAMERAS_PER_PROJECT} cameras per project")
    row = Camera(project_id=project_id, name=name,
                 contract=C.CONTRACT, enabled=enabled,
                 spec_json=_spec_text(specd))
    session.add(row)
    session.flush()
    _write_camera_revision(session, row, command_id=command_id,
                           summary=summary or "Created camera")
    return row


def update_camera(session: Session, row: Camera, *,
                  name: str | None = None, spec: Any = None,
                  enabled: bool | None = None,
                  command_id: str | None = None,
                  summary: str = "") -> Camera:
    if name is not None:
        name = name.strip()
        if not name or len(name) > MAX_CAMERA_NAME:
            _fail(f"camera name is required (≤ {MAX_CAMERA_NAME} chars)")
        row.name = name
    if spec is not None:
        try:
            row.spec_json = _spec_text(C.validate_spec(spec))
        except C.CameraError as exc:
            _fail(str(exc))
    if enabled is not None:
        if not isinstance(enabled, bool):
            _fail("enabled must be a boolean")
        row.enabled = enabled
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_camera_revision(session, row, command_id=command_id,
                           summary=summary or "Updated camera")
    return row


def duplicate_camera(session: Session, row: Camera,
                     name: str | None = None) -> Camera:
    """Independent copy — new camera identity; the spec document is
    carried verbatim (channel/key ids are camera-local)."""
    n = session.execute(
        select(Camera).where(
            Camera.project_id == row.project_id)).scalars().all()
    if len(n) >= MAX_CAMERAS_PER_PROJECT:
        _fail(f"at most {MAX_CAMERAS_PER_PROJECT} cameras per project")
    new_name = ((name or "").strip()
                or f"{row.name} copy")[:MAX_CAMERA_NAME]
    dup = Camera(project_id=row.project_id, name=new_name,
                 contract=row.contract, enabled=row.enabled,
                 spec_json=row.spec_json)
    session.add(dup)
    session.flush()
    _write_camera_revision(session, dup, summary="Duplicated camera")
    return dup


def delete_camera(session: Session, row: Camera) -> None:
    """Refuse while any assignment references the camera or a follow
    configuration binds it — unassign/delete the follow first
    (domain-level referential integrity; the RESTRICT FKs are the
    last line)."""
    bound = session.execute(
        select(CameraAssignment.id).where(
            CameraAssignment.camera_id == row.id)).scalars().all()
    if bound:
        _fail(f"camera '{row.id}' is assigned on {len(bound)} "
              "timeline(s) — unassign before deleting")
    # AVEP-3-I4 — a bound camera_follow is meaningful configuration:
    # explicit referential refusal, never silent deletion.
    from app.domain import camera_follow_store as cfs
    n_follow = cfs.delete_camera_follows(session, row.id)
    if n_follow:
        _fail(f"camera '{row.id}' has a follow configuration — "
              "delete the follow before deleting the camera")
    # AVEP-4-I3 — same RESTRICT for a bound tracking-camera
    # configuration.
    from app.domain import track_camera_store as tcs
    if tcs.count_camera_bindings(session, row.id):
        _fail(f"camera '{row.id}' has a tracking-camera binding — "
              "delete the binding before deleting the camera")
    session.delete(row)
    session.flush()


# ── governed camera operations (UCC surface) ────────────────────────
#
# Ops staged on a copy of the normalized spec — the same
# preview→approval→commit semantics as anim_store.plan_ops /
# spatial_store.plan_binding_ops. Channel ops take ``param`` (channel
# targeting is by parameter — one channel per param per camera).
CAMERA_OP_NAMES = (
    "cam.enable", "cam.static", "cam.reset",
    "key.set", "key.delete", "key.move", "key.interp", "key.curve",
    "path.bind", "path.unbind", "path.enable", "path.mode",
    "path.direction", "path.orientation", "path.static",
    "progress.set", "progress.delete", "progress.move",
    "progress.interp", "progress.curve", "progress.reset")

_CAMERA_OP_FIELDS: dict[str, frozenset] = {
    "cam.enable": frozenset({"op", "enabled"}),
    "cam.static": frozenset({"op", "param", "value"}),
    "cam.reset": frozenset({"op", "params", "clear_keys",
                            "reset_statics"}),
    "key.set": frozenset({"op", "param", "key_id", "frame", "value",
                          "interp", "curve", "replace"}),
    "key.delete": frozenset({"op", "param", "key_id"}),
    "key.move": frozenset({"op", "param", "key_id", "frame", "value",
                           "interp", "curve", "replace"}),
    "key.interp": frozenset({"op", "param", "key_id", "interp"}),
    "key.curve": frozenset({"op", "param", "key_id", "in", "out",
                            "easing", "link", "reset"}),
    "path.bind": frozenset({"op", "path_id", "mode", "direction",
                            "orientation", "orientation_offset_deg",
                            "static_progress", "enabled"}),
    "path.unbind": frozenset({"op"}),
    "path.enable": frozenset({"op", "enabled"}),
    "path.mode": frozenset({"op", "mode"}),
    "path.direction": frozenset({"op", "direction"}),
    "path.orientation": frozenset({"op", "orientation", "offset_deg"}),
    "path.static": frozenset({"op", "value"}),
    "progress.set": frozenset({"op", "key_id", "frame", "value",
                               "interp", "curve", "replace"}),
    "progress.delete": frozenset({"op", "key_id"}),
    "progress.move": frozenset({"op", "key_id", "frame", "value",
                                "interp", "curve", "replace"}),
    "progress.interp": frozenset({"op", "key_id", "interp"}),
    "progress.curve": frozenset({"op", "key_id", "in", "out", "easing",
                                 "link", "reset"}),
    "progress.reset": frozenset({"op", "clear_keys", "reset_static"}),
}


def _progress_value(v: Any) -> float:
    f = _finite(v)
    if not S.PROGRESS_MIN <= f <= S.PROGRESS_MAX:
        _fail(f"progress value {f} outside "
              f"[{S.PROGRESS_MIN}, {S.PROGRESS_MAX}]")
    return f


def _cam_value(param: str, v: Any, *, name: str = "value") -> float:
    try:
        return C.check_value(param, v, name=name)
    except C.CameraError as exc:
        _fail(str(exc))


def _op_param(raw: dict, *, required: bool = True) -> str | None:
    p = raw.get("param")
    if p is None:
        if required:
            _fail("param is required")
        return None
    p = _op_str(p, "param")
    if p not in C.CAMERA_PARAMS:
        _fail(f"unknown camera parameter '{p}'")
    return p


def _normalize_camera_op(raw: Any, idx: int) -> dict:
    """Envelope + field validation for one staged camera operation."""
    if not isinstance(raw, dict):
        _fail(f"operation {idx} must be an object")
    name = raw.get("op")
    if name not in CAMERA_OP_NAMES:
        _fail(f"operation {idx}: unknown camera operation '{name}'")
    extra = set(raw) - _CAMERA_OP_FIELDS[name]
    if extra:
        _fail(f"operation {idx}: unknown field(s) "
              + ", ".join(sorted(extra)))
    o: dict[str, Any] = {"op": name}
    if name in ("path.bind", "path.unbind", "path.enable", "path.mode",
                "path.direction", "path.orientation", "path.static") \
            or name.startswith("progress."):
        if name == "path.bind":
            o["path_id"] = _op_str(raw.get("path_id"), "path_id")
            if raw.get("mode") is not None:
                if raw["mode"] not in S.PROGRESS_MODES:
                    _fail("mode must be one of "
                          + ", ".join(S.PROGRESS_MODES))
                o["mode"] = raw["mode"]
            if raw.get("direction") is not None:
                if raw["direction"] not in S.DIRECTIONS:
                    _fail("direction must be one of "
                          + ", ".join(S.DIRECTIONS))
                o["direction"] = raw["direction"]
            if raw.get("orientation") is not None:
                if raw["orientation"] not in S.ORIENTATIONS:
                    _fail("orientation must be one of "
                          + ", ".join(S.ORIENTATIONS))
                o["orientation"] = raw["orientation"]
            if raw.get("orientation_offset_deg") is not None:
                o["orientation_offset_deg"] = _finite(
                    raw["orientation_offset_deg"])
            if raw.get("static_progress") is not None:
                o["static_progress"] = _progress_value(
                    raw["static_progress"])
            if raw.get("enabled") is not None:
                o["enabled"] = anim_store._op_bool(
                    raw["enabled"], "enabled")
            return o
        if name == "path.unbind":
            return o
        if name == "path.enable":
            o["enabled"] = anim_store._op_bool(raw.get("enabled"),
                                             "enabled")
            return o
        if name == "path.mode":
            v = raw.get("mode")
            if v not in S.PROGRESS_MODES:
                _fail("mode must be one of " + ", ".join(
                    S.PROGRESS_MODES))
            o["mode"] = v
            return o
        if name == "path.direction":
            v = raw.get("direction")
            if v not in S.DIRECTIONS:
                _fail("direction must be one of " + ", ".join(
                    S.DIRECTIONS))
            o["direction"] = v
            return o
        if name == "path.orientation":
            v = raw.get("orientation")
            if v not in S.ORIENTATIONS:
                _fail("orientation must be one of " + ", ".join(
                    S.ORIENTATIONS))
            o["orientation"] = v
            if raw.get("offset_deg") is not None:
                o["offset_deg"] = _finite(raw["offset_deg"])
            return o
        if name == "path.static":
            v = raw.get("value")
            o["value"] = None if v is None else _progress_value(v)
            return o
        # progress.* — the embedded binding's [0,1] progress channel
        # (shot-local frame domain; origin 0).
        if name == "progress.reset":
            for f in ("clear_keys", "reset_static"):
                if raw.get(f) is not None:
                    o[f] = anim_store._op_bool(raw[f], f)
            return o
        if name in ("progress.delete",):
            o["key_id"] = _op_str(raw.get("key_id"), "key_id")
            return o
        o["key_id"] = (None if raw.get("key_id") is None
                       else _op_str(raw["key_id"], "key_id"))
        if "frame" in raw:
            o["frame"] = _op_int(raw["frame"], "frame", 0, 1 << 30)
        if "value" in raw:
            o["value"] = _progress_value(raw["value"])
        if raw.get("interp") is not None:
            o["interp"] = anim_store._op_interp(raw["interp"])
        if raw.get("curve") is not None:
            o["curve"] = anim_store._op_curve(raw["curve"])
        if name in ("progress.set", "progress.move"):
            o["replace"] = raw.get("replace")
            if o["replace"] is not None \
                    and not isinstance(o["replace"], bool):
                _fail("replace must be a boolean")
        if name == "progress.set":
            if o["key_id"] is None and \
                    ("frame" not in o or "value" not in o):
                _fail("progress.set without key_id requires frame "
                      "and value")
            if o["key_id"] is not None and not any(
                    f in o for f in ("frame", "value", "interp",
                                     "curve")):
                _fail("progress.set with key_id must change frame, "
                      "value, interp or curve")
            return o
        if name == "progress.move":
            if o["key_id"] is None:
                _fail("progress.move requires key_id")
            if "frame" not in o:
                _fail("progress.move requires frame")
            return o
        if name == "progress.interp":
            o["interp"] = anim_store._op_interp(raw.get("interp"))
            return o
        if name == "progress.curve":
            o["key_id"] = _op_str(raw.get("key_id"), "key_id")
            if raw.get("in") is not None:
                o["in"] = anim_store._op_tangent_side(raw["in"], "in")
            if raw.get("out") is not None:
                o["out"] = anim_store._op_tangent_side(raw["out"], "out")
            if raw.get("easing") is not None:
                e = _op_str(raw["easing"], "easing")
                if e not in A.EASINGS:
                    _fail("easing must be one of "
                          + ", ".join(sorted(A.EASINGS)))
                o["easing"] = e
            for f in ("reset", "link"):
                if raw.get(f) is not None:
                    o[f] = anim_store._op_bool(raw[f], f)
            n_actions = sum(1 for f in ("easing", "reset", "link")
                            if f in o)
            if n_actions > 1 or (n_actions and ("in" in o or "out" in o)):
                _fail("progress.curve takes exactly one action — "
                      "in/out side edits, easing, link or reset")
            if n_actions == 0 and "in" not in o and "out" not in o:
                _fail("progress.curve requires an action — in/out, "
                      "easing, link or reset")
            return o
    # camera parameter ops
    if name == "cam.enable":
        o["enabled"] = anim_store._op_bool(raw.get("enabled"), "enabled")
        return o
    if name == "cam.static":
        o["param"] = _op_param(raw)
        v = raw.get("value")
        o["value"] = (None if v is None
                      else _cam_value(o["param"], v,
                                      name="value"))
        return o
    if name == "cam.reset":
        if raw.get("params") is not None:
            ps = raw["params"]
            if not isinstance(ps, list) or not ps:
                _fail("params must be a non-empty list")
            o["params"] = []
            for p in ps:
                p = _op_str(p, "param")
                if p not in C.CAMERA_PARAMS:
                    _fail(f"unknown camera parameter '{p}'")
                if p in o["params"]:
                    _fail("params contains duplicates")
                o["params"].append(p)
        for f in ("clear_keys", "reset_statics"):
            if raw.get(f) is not None:
                o[f] = anim_store._op_bool(raw[f], f)
        if not any(f in o for f in ("params", "clear_keys",
                                    "reset_statics")):
            _fail("cam.reset requires params, clear_keys or "
                  "reset_statics")
        return o
    # key.* ops — param-scoped channel targeting.
    o["param"] = _op_param(raw)
    if name == "key.delete":
        o["key_id"] = _op_str(raw.get("key_id"), "key_id")
        return o
    o["key_id"] = (None if raw.get("key_id") is None
                   else _op_str(raw["key_id"], "key_id"))
    if name in ("key.set", "key.move"):
        if "frame" in raw:
            o["frame"] = _op_int(raw["frame"], "frame", 0, 1 << 30)
        if "value" in raw:
            o["value"] = _cam_value(o["param"], raw["value"])
        if raw.get("interp") is not None:
            o["interp"] = anim_store._op_interp(raw["interp"])
        if raw.get("curve") is not None:
            o["curve"] = anim_store._op_curve(raw["curve"])
        o["replace"] = raw.get("replace")
        if o["replace"] is not None and not isinstance(o["replace"],
                                                       bool):
            _fail("replace must be a boolean")
        if name == "key.set":
            if o["key_id"] is None and \
                    ("frame" not in o or "value" not in o):
                _fail("key.set without key_id requires frame and value")
            if o["key_id"] is not None and not any(
                    f in o for f in ("frame", "value", "interp",
                                     "curve")):
                _fail("key.set with key_id must change frame, value, "
                      "interp or curve")
        else:
            if o["key_id"] is None:
                _fail("key.move requires key_id")
            if "frame" not in o:
                _fail("key.move requires frame")
        return o
    if name == "key.interp":
        o["interp"] = anim_store._op_interp(raw.get("interp"))
        return o
    if name == "key.curve":
        o["key_id"] = _op_str(raw.get("key_id"), "key_id")
        if raw.get("in") is not None:
            o["in"] = anim_store._op_tangent_side(raw["in"], "in")
        if raw.get("out") is not None:
            o["out"] = anim_store._op_tangent_side(raw["out"], "out")
        if raw.get("easing") is not None:
            e = _op_str(raw["easing"], "easing")
            if e not in A.EASINGS:
                _fail("easing must be one of "
                      + ", ".join(sorted(A.EASINGS)))
            o["easing"] = e
        for f in ("reset", "link"):
            if raw.get(f) is not None:
                o[f] = anim_store._op_bool(raw[f], f)
        n_actions = sum(1 for f in ("easing", "reset", "link") if f in o)
        if n_actions > 1 or (n_actions and ("in" in o or "out" in o)):
            _fail("key.curve takes exactly one action — in/out side "
                  "edits, easing, link or reset")
        if n_actions == 0 and "in" not in o and "out" not in o:
            _fail("key.curve requires an action — in/out, easing, "
                  "link or reset")
        return o
    return o


# ── staged application ──────────────────────────────────────────────

def _chd(spec: dict, param: str) -> dict:
    return (spec["channels"].get(param)
            or {"static_value": None, "keys": [], "enabled": True})


def _ensure_chd(spec: dict, param: str) -> dict:
    ch = spec["channels"].get(param)
    if ch is None:
        ch = {"static_value": None, "keys": [], "enabled": True}
        spec["channels"][param] = ch
    return ch


def _contract_channel(param: str, chd: dict) -> A.Channel:
    ks = tuple(A.Keyframe(id=k.get("id"), frame=k["frame"],
                          value=k.get("value"),
                          interp=k.get("interp", "linear"),
                          curve=k.get("curve"))
               for k in chd["keys"])
    try:
        return A.Channel(param=C.CARRIER_PARAM,
                         time_domain=C.CHANNEL_TIME_DOMAIN,
                         enabled=chd.get("enabled", True),
                         static_value=(
                             C.CAMERA_PARAMS[param][0]
                             if chd.get("static_value") is None
                             else chd["static_value"]),
                         keys=ks)
    except A.AnimError as exc:
        _fail(f"{param}: {exc}")


def _validate_staged_chd(param: str, chd: dict) -> None:
    _contract_channel(param, chd)


def _find_key(keys: list, key_id: str) -> dict | None:
    for k in keys:
        if k.get("id") == key_id:
            return k
    return None


def _derived_tangents(chd: dict) -> dict:
    """{(key-index, side): resolved (s,w)} for DERIVED tangent sides
    shaping a bezier segment — anim_store's convention verbatim."""
    keys = tuple(A.Keyframe(id=k.get("id"), frame=k["frame"],
                            value=k.get("value"),
                            interp=k.get("interp", "linear"),
                            curve=k.get("curve"))
                 for k in chd["keys"])
    out = {}
    for i, k in enumerate(keys):
        for side in ("in", "out"):
            active = (k.interp == "bezier" if side == "out"
                      else i > 0 and keys[i - 1].interp == "bezier")
            if not active:
                continue
            mode = A.curve_side(k, side).get("mode", "auto")
            if mode in ("auto", "linear"):
                out[(i, side)] = A.resolve_tangent(keys, i, side)
    return out


def _tangent_recompute(pre: dict, post: dict, keys: list) -> list:
    out = []
    for (i, side), after in post.items():
        before = pre.get((i, side))
        if before != after:
            out.append({"key_id": keys[i].get("id"), "side": side,
                        "before": (None if before is None else
                                   {"s": before[0], "w": before[1]}),
                        "after": {"s": after[0], "w": after[1]}})
    return out


def _key_channel_view(keys: list, static_value) -> dict:
    """Channel-shaped dict for the shared tangent machinery."""
    return {"static_value": static_value, "keys": keys}


def _key_insert(keys: list, o: dict, eff: dict, *,
                channel: str) -> dict:
    """Insert at a frame (set without key_id) — collision displaces
    only with replace=true; provisional id assigned at commit."""
    frame = o["frame"]
    existing = next((k for k in keys if k["frame"] == frame), None)
    displaced = None
    if existing is not None:
        if not o.get("replace"):
            _fail(f"keyframe collision at channel frame {frame} — "
                  f"pass replace=true to displace "
                  f"'{existing.get('id')}'")
        keys.remove(existing)
        displaced = existing.get("id")
    key = {"id": None, "frame": frame, "value": o["value"],
           "interp": o.get("interp", "linear")}
    if o.get("curve") is not None:
        key["curve"] = o["curve"]
    keys.append(key)
    keys.sort(key=lambda k: k["frame"])
    eff.update(action="create_key", key_id=None, provisional_key=True,
               resolved_frame=frame, resolved_frame_domain=channel,
               displaced_key_id=displaced,
               after={"frame": frame, "value": o["value"],
                      "interp": key["interp"],
                      **({"curve": key["curve"]} if "curve" in key
                         else {})})
    return eff


def _key_update(keys: list, o: dict, eff: dict, *,
                channel: str, what: str) -> dict:
    """set-with-id / move shared core — collision + replace semantics
    identical to anim_store's staged key ops."""
    key = _find_key(keys, o.get("key_id"))
    if key is None:
        _fail(f"keyframe '{o.get('key_id')}' not found on the {what}")
    before = dict(key)
    if "frame" in o and o["frame"] != key["frame"]:
        new_f = o["frame"]
        displaced = None
        other = next((k for k in keys
                      if k is not key and k["frame"] == new_f), None)
        if other is not None:
            if not o.get("replace"):
                _fail(f"keyframe collision at channel frame {new_f} "
                      f"— pass replace=true to displace "
                      f"'{other.get('id')}'")
            keys.remove(other)
            displaced = other.get("id")
        key["frame"] = new_f
        eff["displaced_key_id"] = displaced
        eff["resolved_frame"] = new_f
    if "value" in o:
        key["value"] = o["value"]
    if "interp" in o:
        key["interp"] = o["interp"]
    if "curve" in o:
        key["curve"] = o["curve"]
    keys.sort(key=lambda k: k["frame"])
    eff.update(action="update_key", key_id=key.get("id"),
               resolved_frame=key["frame"],
               resolved_frame_domain=channel,
               before=before, after=dict(key))
    return eff


def _key_delete(keys: list, key_id: str, *, what: str) -> dict:
    key = _find_key(keys, key_id)
    if key is None:
        _fail(f"keyframe '{key_id}' not found on the {what}")
    keys.remove(key)
    return key


def _key_interp(keys: list, o: dict, eff: dict, *, what: str) -> dict:
    eff["interp"] = o["interp"]
    if o.get("key_id") is not None:
        key = _find_key(keys, o["key_id"])
        if key is None:
            _fail(f"keyframe '{o['key_id']}' not found on the {what}")
        key["interp"] = o["interp"]
        eff.update(action="set_interp", key_id=key["id"],
                   after={"interp": o["interp"]})
        return eff
    # No key_id — apply to the segment LEAVING each key (the last
    # key's interp is inert), the anim_store convention.
    targets = [k for k in keys
               if keys and k["frame"] < keys[-1]["frame"]]
    for k in targets:
        k["interp"] = o["interp"]
    eff.update(action="set_interp", key_id=None,
               affected_keys=len(targets),
               note="interp applies to the segment LEAVING each key; "
                    "the last key's interp is inert")
    return eff


def _key_curve(keys: list, o: dict, eff: dict, *, what: str) -> dict:
    """curve semantics identical to spatial_store's progress.curve —
    reset / link (unified pair) / easing (out on this key + in on the
    next) / per-side tangent edits."""
    key = _find_key(keys, o["key_id"])
    if key is None:
        _fail(f"keyframe '{o['key_id']}' not found on the {what}")
    before_curve = copy.deepcopy(key.get("curve"))
    curve = dict(key.get("curve") or {})
    idx = next(i for i, k in enumerate(keys) if k is key)
    keys_contract = tuple(A.Keyframe(
        id=k.get("id"), frame=k["frame"], value=k.get("value"),
        interp=k.get("interp", "linear"), curve=k.get("curve"))
        for k in keys)
    if o.get("reset"):
        key.pop("curve", None)
        eff.update(action="reset_tangent", key_id=key.get("id"),
                   before_curve=before_curve)
        return eff
    if o.get("link"):
        si = curve.get("in") or {}
        so = curve.get("out") or {}
        base = si if si.get("mode") != "auto" else so
        s_val = base.get("s")
        if s_val is None:
            s_val = A.resolve_tangent(keys_contract, idx, "in")[0]
        key["curve"] = {
            "in": {"mode": "unified", "s": s_val,
                   "w": (curve.get("in") or {}).get("w", 0.5)},
            "out": {"mode": "unified", "s": s_val,
                    "w": (curve.get("out") or {}).get("w", 0.5)}}
        eff.update(action="link_tangent", key_id=key.get("id"),
                   before_curve=before_curve,
                   after_curve=copy.deepcopy(key["curve"]))
        return eff
    if o.get("easing"):
        nxt = keys[idx + 1] if idx + 1 < len(keys) else None
        if nxt is None:
            _fail("easing applies to the segment LEAVING a key — "
                  "the last key has no outgoing segment")
        tin, tout = A.easing_tangents(
            o["easing"], key["value"], nxt["value"],
            nxt["frame"] - key["frame"])
        key["curve"] = {"out": tout}
        nxt_c = dict(nxt.get("curve") or {})
        nxt_c["in"] = tin
        nxt["curve"] = nxt_c
        eff.update(action="apply_easing", easing=o["easing"],
                   key_id=key.get("id"), before_curve=before_curve,
                   after_curve=copy.deepcopy(key.get("curve")),
                   next_key_id=nxt.get("id"),
                   next_after_curve=copy.deepcopy(nxt_c))
        return eff
    for side_name in ("in", "out"):
        sd = o.get(side_name)
        if sd is None:
            continue
        side = dict(curve.get(side_name) or {})
        if "mode" in sd:
            side["mode"] = sd["mode"]
            if sd["mode"] in ("auto", "flat", "linear"):
                side.pop("s", None)
                side.pop("w", None)
        if "s" in sd:
            side["s"] = sd["s"]
        if "w" in sd:
            side["w"] = sd["w"]
        curve[side_name] = side or None
    key["curve"] = ({k2: v for k2, v in curve.items() if v is not None}
                    or None)
    eff.update(action="set_tangent", key_id=key.get("id"),
               before_curve=before_curve,
               after_curve=copy.deepcopy(key.get("curve")))
    return eff


def _stage_camera_op(spec: dict, staged: dict, o: dict) -> dict:
    """Apply one normalized op to the staged spec; ``staged`` carries
    the row-level enabled flag. Returns the audit/effect record."""
    name = o["op"]
    if name == "cam.enable":
        before = staged["enabled"]
        staged["enabled"] = o["enabled"]
        return {"op": name, "action": "enable", "before": before,
                "after": o["enabled"],
                "note": ("committed enabled camera state is "
                         "unsupported for render/export — it will "
                         "refuse honestly (AVEP-3-I5 scope)"
                         if o["enabled"] else
                         "camera disabled — it resolves neutral")}
    if name == "cam.static":
        ch = _ensure_chd(spec, o["param"])
        before = ch["static_value"]
        ch["static_value"] = o["value"]
        _validate_staged_chd(o["param"], ch)
        return {"op": name, "param": o["param"], "action": "static",
                "before": before, "after": o["value"],
                "note": "static value is the evaluated default while "
                        "no keys are present"}
    if name == "cam.reset":
        params = o.get("params") or list(C.CAMERA_PARAMS)
        removed = 0
        for p in params:
            ch = spec["channels"].get(p)
            if ch is None:
                continue
            if o.get("clear_keys"):
                removed += len(ch["keys"])
                ch["keys"].clear()
            if o.get("reset_statics"):
                ch["static_value"] = None
            _validate_staged_chd(p, ch)
        return {"op": name, "action": "reset", "params": params,
                "removed_keyframes": removed,
                "clear_keys": bool(o.get("clear_keys")),
                "reset_statics": bool(o.get("reset_statics"))}
    if name.startswith("key."):
        p = o["param"]
        ch = _ensure_chd(spec, p)
        eff: dict[str, Any] = {"op": name, "param": p}
        pre_tan = _derived_tangents(ch)

        def _finish() -> dict:
            _validate_staged_chd(p, ch)
            rec = _tangent_recompute(pre_tan, _derived_tangents(ch),
                                     ch["keys"])
            if rec:
                eff["auto_recomputed"] = rec
            return eff

        if name == "key.set":
            if o.get("key_id") is None:
                _key_insert(ch["keys"], o, eff,
                            channel=C.CHANNEL_TIME_DOMAIN)
            else:
                _key_update(ch["keys"], o, eff,
                            channel=C.CHANNEL_TIME_DOMAIN,
                            what=f"'{p}' channel")
            return _finish()
        if name == "key.move":
            _key_update(ch["keys"], o, eff,
                        channel=C.CHANNEL_TIME_DOMAIN,
                        what=f"'{p}' channel")
            eff["action"] = "move_key"
            return _finish()
        if name == "key.delete":
            gone = _key_delete(ch["keys"], o["key_id"],
                               what=f"'{p}' channel")
            eff.update(action="delete_key", key_id=o["key_id"],
                       destructive=True, before=gone,
                       after={"key_count": len(ch["keys"]),
                              "static_value": ch["static_value"]})
            return _finish()
        if name == "key.interp":
            _key_interp(ch["keys"], o, eff, what=f"'{p}' channel")
            return _finish()
        if name == "key.curve":
            _key_curve(ch["keys"], o, eff, what=f"'{p}' channel")
            return _finish()
    # ── embedded path binding ops ──
    if name == "path.bind":
        pb = dict(S.BINDING_DEFAULTS)
        pb["path_id"] = o["path_id"]
        for f in ("mode", "direction", "orientation",
                  "orientation_offset_deg", "static_progress",
                  "enabled"):
            if f in o:
                pb[f] = o[f]
        # spatialbind/v1 convention: bindings are created DISABLED —
        # path.enable is a separate governed op; an enabled path
        # driving the camera is never a silent side effect of bind.
        spec["path"] = pb
        return {"op": name, "action": "bind", "path_id": o["path_id"],
                "note": "camera position is driven by the bound "
                        "spatial path in shot-local frames"}
    if name == "path.unbind":
        if not spec.get("path"):
            _fail("camera has no path binding")
        spec["path"] = None
        return {"op": name, "action": "unbind"}
    pb = spec.get("path")
    if pb is None:
        _fail("camera has no path binding — path.bind first")
    if name == "path.enable":
        before = pb["enabled"]
        pb["enabled"] = o["enabled"]
        return {"op": name, "action": "enable", "before": before,
                "after": o["enabled"]}
    if name == "path.mode":
        before = pb["mode"]
        pb["mode"] = o["mode"]
        return {"op": name, "action": "mode", "before": before,
                "after": o["mode"],
                "note": ("distance-normalized progress maps u to arc "
                         "length" if o["mode"] == "distance"
                         else "raw parameterized progress maps u "
                              "uniformly across segments")}
    if name == "path.direction":
        before = pb["direction"]
        pb["direction"] = o["direction"]
        return {"op": name, "action": "direction", "before": before,
                "after": o["direction"]}
    if name == "path.orientation":
        before = {"orientation": pb["orientation"],
                  "offset_deg": pb["orientation_offset_deg"]}
        pb["orientation"] = o["orientation"]
        if "offset_deg" in o:
            pb["orientation_offset_deg"] = o["offset_deg"]
        return {"op": name, "action": "orientation", "before": before,
                "after": {"orientation": pb["orientation"],
                          "offset_deg": pb["orientation_offset_deg"]}}
    if name == "path.static":
        before = pb["static_progress"]
        pb["static_progress"] = o["value"]
        return {"op": name, "action": "static", "before": before,
                "after": (S.PROGRESS_MIN if o["value"] is None
                          else o["value"])}
    if name.startswith("progress."):
        ch = _key_channel_view(pb["keys"], pb["static_progress"])
        eff = {"op": name}
        pre_tan = _derived_tangents(ch)

        def _pfinish() -> dict:
            try:
                S.validate_binding_state(pb)
            except S.SpatialError as exc:
                _fail(f"path binding: {exc}")
            rec = _tangent_recompute(pre_tan, _derived_tangents(ch),
                                     pb["keys"])
            if rec:
                eff["auto_recomputed"] = rec
            return eff

        if name == "progress.set":
            if o.get("key_id") is None:
                _key_insert(pb["keys"], o, eff,
                            channel=pb["time_domain"])
            else:
                _key_update(pb["keys"], o, eff,
                            channel=pb["time_domain"],
                            what="progress channel")
            return _pfinish()
        if name == "progress.move":
            _key_update(pb["keys"], o, eff, channel=pb["time_domain"],
                        what="progress channel")
            eff["action"] = "move_key"
            return _pfinish()
        if name == "progress.delete":
            gone = _key_delete(pb["keys"], o["key_id"],
                               what="progress channel")
            eff.update(action="delete_key", key_id=o["key_id"],
                       destructive=True, before=gone,
                       after={"key_count": len(pb["keys"]),
                              "static_progress":
                                  pb["static_progress"]})
            return _pfinish()
        if name == "progress.interp":
            _key_interp(pb["keys"], o, eff, what="progress channel")
            return _pfinish()
        if name == "progress.curve":
            _key_curve(pb["keys"], o, eff, what="progress channel")
            return _pfinish()
        if name == "progress.reset":
            removed = 0
            if o.get("clear_keys"):
                removed = len(pb["keys"])
                pb["keys"].clear()
            if o.get("reset_static"):
                pb["static_progress"] = None
            eff.update(action="reset", removed_keyframes=removed,
                       static_progress=pb["static_progress"])
            return _pfinish()
    _fail(f"unhandled camera op '{name}'")


def _stamp_spec_key_ids(spec: dict) -> None:
    """Every stored keyframe gets a stable identity at write time —
    preview reports provisional keys (the spatial convention)."""
    for chd in (spec.get("channels") or {}).values():
        for k in chd.get("keys", []):
            if not k.get("id"):
                k["id"] = new_id()
    pb = spec.get("path")
    if pb:
        for k in pb.get("keys", []):
            if not k.get("id"):
                k["id"] = new_id()


def plan_camera_ops(session: Session, row: Camera, ops: list) -> dict:
    """Stage normalized camera ops against one camera row. Returns the
    proposed spec + effects; nothing persists (the preview path
    discards ``state``; commit writes it)."""
    if not isinstance(ops, list) or not ops:
        _fail("operations must be a non-empty list")
    if len(ops) > BATCH_MAX_OPS:
        _fail(f"at most {BATCH_MAX_OPS} camera operations per batch "
              f"(got {len(ops)})")
    spec = copy.deepcopy(camera_spec(row))
    staged = {"enabled": bool(row.enabled)}
    # Path-binding ops need the bound path to exist in this project.
    effects = []
    for idx, raw in enumerate(ops):
        o = _normalize_camera_op(raw, idx)
        if o["op"] == "path.bind":
            prow = session.execute(
                select(SpatialPath).where(
                    SpatialPath.id == o["path_id"],
                    SpatialPath.project_id == row.project_id)
            ).scalar_one_or_none()
            if prow is None:
                _fail(f"spatial path '{o['path_id']}' not found")
        effects.append(_stage_camera_op(spec, staged, o))
    try:
        C.validate_spec(spec)
    except C.CameraError as exc:
        _fail(str(exc))
    return {"state": spec, "enabled": staged["enabled"],
            "effects": effects}


def commit_camera_ops(session: Session, row: Camera, ops: list, *,
                      command_id: str | None, summary: str
                      ) -> list[dict]:
    """Validate, stage and persist camera ops in the caller's
    transaction, then bump the camera revision once."""
    plan = plan_camera_ops(session, row, ops)
    state = plan["state"]
    _stamp_spec_key_ids(state)
    row.spec_json = _spec_text(C.validate_spec(state))
    row.enabled = plan["enabled"]
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_camera_revision(session, row, command_id=command_id,
                           summary=summary)
    return plan["effects"]


# ── assignments (timeline-scoped shot activation) ───────────────────

def _assignment_row(session: Session, timeline_id: str,
                    shot_id: str | None) -> CameraAssignment | None:
    q = select(CameraAssignment).where(
        CameraAssignment.timeline_id == timeline_id)
    if shot_id is None:
        q = q.where(CameraAssignment.shot_id.is_(None))
    else:
        q = q.where(CameraAssignment.shot_id == shot_id)
    return session.execute(q).scalar_one_or_none()


def list_assignments(session: Session, timeline_id: str
                     ) -> list[CameraAssignment]:
    return session.execute(
        select(CameraAssignment).where(
            CameraAssignment.timeline_id == timeline_id)
        .order_by(CameraAssignment.shot_id.is_(None),
                  CameraAssignment.shot_id,
                  CameraAssignment.id)).scalars().all()


def assignment_state(row: CameraAssignment) -> dict:
    return {"id": row.id, "timeline_id": row.timeline_id,
            "shot_id": row.shot_id, "camera_id": row.camera_id}


def assignments_snapshot(session: Session, timeline_id: str) -> list:
    """Persisted-shape for the timeline snapshot — stable ids +
    references only (camera state lives on the camera entity)."""
    return [assignment_state(r) for r in
            list_assignments(session, timeline_id)]


def assign_camera(session: Session, tl: Timeline, *,
                  shot_id: str | None, camera: Camera) -> tuple:
    """Activate ``camera`` for one shot (or the timeline fallback when
    ``shot_id`` is None). Declared replacement: an existing assignment
    for the same scope is re-pointed, never duplicated — deterministic
    one-active-camera-per-scope."""
    existing = _assignment_row(session, tl.id, shot_id)
    if existing is not None:
        replaced = existing.camera_id != camera.id
        existing.camera_id = camera.id
        existing.updated_at = utcnow()
        session.flush()
        return existing, replaced
    row = CameraAssignment(id=new_id(), project_id=tl.project_id,
                           timeline_id=tl.id, shot_id=shot_id,
                           camera_id=camera.id)
    session.add(row)
    session.flush()
    return row, False


def unassign_camera(session: Session, tl: Timeline, *,
                    shot_id: str | None) -> bool:
    row = _assignment_row(session, tl.id, shot_id)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True


def restore_assignments(session: Session, tl: Timeline,
                        snap_list: Any) -> None:
    """Reconcile the assignment set to a timeline snapshot — the
    crossfade convention: absent ids drop, missing ids recreate with
    their original identities (pre-I3 snapshots carry no key → the set
    clears, matching 'no assignments existed')."""
    snap = snap_list if isinstance(snap_list, list) else []
    want = {a["id"]: a for a in snap if isinstance(a, dict)
            and a.get("id")}
    for r in list_assignments(session, tl.id):
        if r.id not in want:
            session.delete(r)
        else:
            sa = want[r.id]
            for f in ("shot_id", "camera_id"):
                if f in sa:
                    setattr(r, f, sa[f])
    for sa in snap:
        if not isinstance(sa, dict) or not sa.get("id"):
            continue
        if session.get(CameraAssignment, sa["id"]) is not None:
            continue
        # Referential safety: a shot deleted after the snapshot (the
        # assignment CASCADE-dropped with it) or a camera since removed
        # must not resurrect an FK-violating row.
        sid = sa.get("shot_id")
        if sid and session.get(Shot, sid) is None:
            continue
        if sa.get("camera_id") and session.get(
                Camera, sa["camera_id"]) is None:
            continue
        session.add(CameraAssignment(
            id=sa["id"], project_id=tl.project_id,
            timeline_id=tl.id, shot_id=sid,
            camera_id=sa.get("camera_id")))
    session.flush()


def copy_timeline_assignments(session: Session, dst: Timeline,
                              src_timeline_id: str,
                              shot_map: dict | None = None,
                              camera_map: dict | None = None) -> None:
    """Timeline/project duplication — assignments copy with stable
    semantics; shot/camera ids remap through the caller's id maps
    (same-project timeline.duplicate passes identity maps)."""
    for r in list_assignments(session, src_timeline_id):
        cam = (camera_map or {}).get(r.camera_id, r.camera_id)
        sid = (shot_map or {}).get(r.shot_id or "", r.shot_id)
        session.add(CameraAssignment(
            id=new_id(), project_id=dst.project_id,
            timeline_id=dst.id, shot_id=sid, camera_id=cam))
    session.flush()


def copy_project_cameras(session: Session, src_project_id: str,
                         dst_project_id: str,
                         path_idmap: dict[str, str]) -> dict[str, str]:
    """Project duplication — every camera copies to a fresh identity;
    embedded path-binding refs remap through the copied-path map."""
    idmap: dict[str, str] = {}
    for r in session.execute(
            select(Camera).where(Camera.project_id == src_project_id)
            .order_by(Camera.name, Camera.id)).scalars().all():
        nid = new_id()
        idmap[r.id] = nid
        spec = camera_spec(r)
        pb = spec.get("path")
        if pb and pb.get("path_id"):
            pb["path_id"] = path_idmap.get(pb["path_id"],
                                           pb["path_id"])
        session.add(Camera(
            id=nid, project_id=dst_project_id, name=r.name,
            contract=r.contract, enabled=r.enabled,
            spec_json=C.canonical_spec_json(spec)))
    session.flush()
    return idmap


def delete_project_cameras(session: Session, project_id: str) -> None:
    """project.delete pre-cascade: assignment rows + camera rows are
    dropped before the project cascade so the RESTRICT FK can't let
    cascade order decide (the spatial binding/path convention)."""
    for r in session.execute(
            select(CameraAssignment).where(
                CameraAssignment.project_id == project_id)
    ).scalars().all():
        session.delete(r)
    # AVEP-3-I4 — follow rows drop before their cameras (RESTRICT).
    from app.domain import camera_follow_store as cfs
    cfs.delete_project_follows(session, project_id)
    # AVEP-4-I3 — tracking-camera bindings drop before their cameras
    # (RESTRICT — same convention).
    from app.domain import track_camera_store as tcs
    tcs.delete_project_bindings(session, project_id)
    for r in session.execute(
            select(Camera).where(Camera.project_id == project_id)
    ).scalars().all():
        session.delete(r)
    session.flush()


# ── resolution ──────────────────────────────────────────────────────

def _path_doc_for(session: Session, project_id: str,
                  path_id: str | None) -> S.SpatialPathDoc | None:
    if not path_id:
        return None
    row = session.execute(
        select(SpatialPath).where(
            SpatialPath.id == path_id,
            SpatialPath.project_id == project_id)).scalar_one_or_none()
    if row is None:
        return None  # dangling ref → the path contribution is inert
    try:
        return S.parse_path_geometry(row.geometry_json)
    except S.SpatialError as exc:
        _fail(f"spatial path {row.id}: {exc}")


def clip_camera(session: Session, tl: Timeline, clip: TimelineClip
                ) -> dict:
    """The persisted camera state resolving for one clip — the
    shot-scoped assignment for ``clip.shot_id`` when present, else the
    timeline-wide fallback, else no camera. Returns::

        {"version": 1,
         "camera": null | {"id", "name", "enabled", "spec"},
         "assignment": null | {"id", "shot_id", "camera_id"},
         "source": "shot" | "timeline" | None,
         "follow": null | {"id", "enabled", "spec", "revision"}}

    ``camera.enabled`` False means a committed-but-inert camera —
    neutral behavior preserved (never a silent omission: the EDL
    carries the committed state). ``follow`` is the AVEP-3-I4
    camerafollow/v1 bound to the resolved camera — a committed
    enabled follow composes only when its camera is enabled (an
    enabled camera already refuses render/export honestly; a disabled
    camera makes the follow inert).
    """
    shot_id = getattr(clip, "shot_id", None)
    row = (_assignment_row(session, tl.id, shot_id)
           if shot_id else None)
    source = "shot" if row is not None else None
    if row is None:
        row = _assignment_row(session, tl.id, None)
        source = "timeline" if row is not None else None
    cam_state = None
    if row is not None:
        cam = session.get(Camera, row.camera_id)
        if cam is not None and cam.project_id == tl.project_id:
            cam_state = {"id": cam.id, "name": cam.name,
                         "enabled": bool(cam.enabled),
                         "spec": camera_spec(cam)}
    # AVEP-3-I4 — the follow bound to the resolved camera rides the
    # same serialization (committed state, never silently omitted).
    from app.domain import camera_follow_store as cfs
    follow = cfs.clip_camera_follow(
        session, cam_state["id"] if cam_state else None)
    # AVEP-4-I3 — the tracking-camera binding bound to the resolved
    # camera rides the same serialization (committed state, never
    # silently omitted; mutually exclusive with an enabled follow —
    # both stores enforce the exclusion at enable time).
    from app.domain import track_camera_store as tcs
    trackcamera = tcs.clip_camera_trackcamera(
        session, cam_state["id"] if cam_state else None)
    return {"version": PERSIST_VERSION,
            "camera": cam_state,
            "assignment": (assignment_state(row) if row is not None
                           else None),
            "source": source,
            "follow": follow,
            "trackcamera": trackcamera}


def timeline_camera_state(session: Session, tl: Timeline) -> dict:
    """The resolved camera state for the TIMELINE scope — the
    fallback the active-camera resolution applies on frames no video
    clip covers (gaps). Same serialization shape as ``clip_camera``
    so the render authority is uniform; ``source`` is always
    ``"timeline"`` (or None when unassigned)."""
    row = _assignment_row(session, tl.id, None)
    cam_state = None
    if row is not None:
        cam = session.get(Camera, row.camera_id)
        if cam is not None and cam.project_id == tl.project_id:
            cam_state = {"id": cam.id, "name": cam.name,
                         "enabled": bool(cam.enabled),
                         "spec": camera_spec(cam)}
    from app.domain import camera_follow_store as cfs
    follow = cfs.clip_camera_follow(
        session, cam_state["id"] if cam_state else None)
    from app.domain import track_camera_store as tcs
    trackcamera = tcs.clip_camera_trackcamera(
        session, cam_state["id"] if cam_state else None)
    return {"version": PERSIST_VERSION,
            "camera": cam_state,
            "assignment": (assignment_state(row) if row is not None
                           else None),
            "source": "timeline" if row is not None else None,
            "follow": follow,
            "trackcamera": trackcamera}


def eval_clip_camera(session: Session, tl: Timeline, clip: TimelineClip,
                     clip_local_frame: int, comp_w: float, comp_h: float
                     ) -> dict:
    """Resolved camera for one clip at a shot-local frame.

    Deterministic resolution: shot-scoped assignment → timeline
    fallback → no camera. A missing/dangling camera reference, a
    disabled camera, or no assignment resolves NEUTRAL — never a
    silent guess."""
    st = clip_camera(session, tl, clip)
    cam = st["camera"]
    out = {"camera_id": None, "assignment_id": None,
           "enabled": False, "neutral": True,
           "params": dict(C.NEUTRAL_PARAMS)}
    if cam is None:
        return out
    out["camera_id"] = cam["id"]
    out["assignment_id"] = st["assignment"]["id"]
    if not cam["enabled"]:
        return out
    spec = cam["spec"]
    path_doc = _path_doc_for(
        session, tl.project_id,
        (spec.get("path") or {}).get("path_id"))
    ev = C.eval_camera(spec, clip_local_frame, path_doc=path_doc)
    out["params"] = ev["params"]
    out["neutral"] = C.is_neutral(ev["params"])
    out["enabled"] = True
    return out


def timeline_camera_at(session: Session, tl: Timeline,
                       tl_frame: int) -> dict:
    """Deterministic active-camera resolution for a timeline frame:
    the topmost video-track clip covering the frame wins (compositor
    draw order — later lanes composite on top); its resolved camera
    (shot scope else timeline fallback) is returned with the shot-local
    evaluation frame. Gaps on every lane → the timeline fallback.
    Conflicting shot assignments are impossible by schema (unique
    (timeline, shot)); there is never an ambiguous result."""
    from app.domain import timeline as tld
    clips = tld.list_clips(session, tl.id)
    track_pos = {t.id: (t.position, t.id)
                 for t in tld.list_tracks(session, tl.id)
                 if t.kind == "video"}
    best = None
    for c in clips:
        if c.track_id not in track_pos:
            continue
        end = c.start_frames + tld.clip_tl_extent(c, tl)
        if c.start_frames <= tl_frame < end:
            key = (track_pos[c.track_id][0], c.start_frames, c.id)
            if best is None or key > best[0]:
                best = (key, c)
    if best is None:
        # Timeline fallback covers a frame with no video clip.
        row = _assignment_row(session, tl.id, None)
        if row is None:
            return {"clip_id": None, "shot_id": None, "camera_id": None,
                    "source": None, "channel_frame": tl_frame}
        return {"clip_id": None, "shot_id": None,
                "camera_id": row.camera_id,
                "assignment_id": row.id, "source": "timeline",
                "channel_frame": tl_frame}
    clip = best[1]
    st = clip_camera(session, tl, clip)
    cam = st["camera"] or {}
    return {"clip_id": clip.id, "shot_id": clip.shot_id,
            "camera_id": cam.get("id"),
            "assignment_id": (st["assignment"] or {}).get("id"),
            "source": st["source"],
            "enabled": bool(cam.get("enabled")),
            "channel_frame": tl_frame - clip.start_frames}
