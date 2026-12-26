"""AVEP-1-I2 — durable animation persistence for timeline clips.

``anim_channels`` rows are the physical representation of the I1
``animation.Channel`` contract: one row per channel on one clip, key
state riding ``keys_json`` as a canonical JSON list whose entries
carry stable ids (``{id, frame, value, interp, curve?}``). Validation
at this boundary goes through the I1 contract objects — malformed
serialized state is rejected, never silently normalized.

Coordinate model: channel keyframes live in the channel's own time
domain. For ``clip_local`` channels the origin is the clip's timeline
start — STABLE across moves, ripples and trims (IA-R02). A split
makes the right fragment a new clip whose own start lands ``cut_off``
timeline frames after the origin; the fragment stores the offset as
``origin_tl_frames = -cut_off`` so no keyframe is rewritten (IA-R03).
Evaluation maps a clip-local frame ``g`` to channel frame
``g - origin_tl_frames``.

Write path: ``set_clip_animation`` is the internal service the future
governed I3 command surface will call; it is atomic (one replace per
clip inside the caller's transaction) and validated end-to-end.
"""
from __future__ import annotations

import copy
import json
from fractions import Fraction
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import AnimChannel, Timeline, TimelineClip, new_id
from app.domain import animation as A
from app.domain.timeline import TimelineError

PERSIST_VERSION = 1

# Domains produced by increment-2 lifecycle operations. composition
# and normalized remain representation-reserved (the schema admits
# them; no I2 operation creates them, and lifecycle ops pass their
# rows through verbatim).
_OPERATIONAL_DOMAINS = ("clip_local", "source_content")


class AnimStoreError(TimelineError):
    """Persistence-boundary violation — same 422 surface as
    TimelineError; malformed or inconsistent animation state is
    refused, never silently normalized."""


def _fail(msg: str) -> None:
    raise AnimStoreError(msg)


# ---------- row <-> contract ----------

def _key_to_json(k: A.Keyframe) -> dict:
    d: dict[str, Any] = {"id": k.id, "frame": k.frame, "value": k.value,
                         "interp": k.interp}
    if k.curve is not None:
        d["curve"] = k.curve
    return d


def _key_from_json(d: Any) -> A.Keyframe:
    if not isinstance(d, dict):
        _fail("keyframe entry must be an object")
    return A.Keyframe(frame=d.get("frame"), value=d.get("value"),
                      interp=d.get("interp", "linear"),
                      curve=d.get("curve"), id=d.get("id"))


def _row_to_channel(row: AnimChannel) -> A.Channel:
    try:
        keys_raw = json.loads(row.keys_json or "[]")
    except (TypeError, ValueError) as exc:
        _fail(f"anim channel {row.id}: malformed keys_json ({exc})")
    if not isinstance(keys_raw, list):
        _fail(f"anim channel {row.id}: keys_json must be a list")
    try:
        return A.Channel(
            param=row.param, time_domain=row.time_domain,
            enabled=bool(row.enabled), static_value=row.static_value,
            id=row.id, keys=tuple(_key_from_json(k) for k in keys_raw))
    except A.AnimError as exc:
        _fail(f"anim channel {row.id}: {exc}")


def _channel_to_keys_json(ch: A.Channel) -> str:
    return A.canonical_json([_key_to_json(k) for k in ch.keys])


def _channel_to_row(project_id: str, clip_id: str, ch: A.Channel,
                    origin_tl_frames: int) -> AnimChannel:
    return AnimChannel(
        id=ch.id or new_id(), project_id=project_id, clip_id=clip_id,
        param=ch.param, time_domain=ch.time_domain,
        enabled=ch.enabled, static_value=ch.static_value,
        origin_tl_frames=origin_tl_frames,
        keys_json=_channel_to_keys_json(ch))


def list_clip_rows(session: Session, clip_id: str) -> list[AnimChannel]:
    return session.execute(
        select(AnimChannel).where(AnimChannel.clip_id == clip_id)
        .order_by(AnimChannel.param, AnimChannel.id)).scalars().all()


def load_clip_animation(session: Session, clip_id: str
                        ) -> dict[str, tuple[A.Channel, int]]:
    """{param: (Channel, origin_tl_frames)} for one clip."""
    return {r.param: (_row_to_channel(r), r.origin_tl_frames)
            for r in list_clip_rows(session, clip_id)}


def clip_anim_state(session: Session, clip_id: str) -> dict[str, Any]:
    """Persisted-shape state for snapshots/serialization — channel
    dicts sorted by param for determinism."""
    channels = []
    for r in list_clip_rows(session, clip_id):
        ch = _row_to_channel(r)
        channels.append({
            "id": r.id, "param": r.param, "time_domain": r.time_domain,
            "enabled": r.enabled, "static_value": r.static_value,
            "origin_tl_frames": r.origin_tl_frames,
            "keys": [_key_to_json(k) for k in ch.keys]})
    return {"version": PERSIST_VERSION, "channels": channels}


# ---------- validation ----------

def _check_id(v: Any, what: str) -> str:
    if not isinstance(v, str) or not v:
        _fail(f"{what} must be a non-empty string")
    if len(v) > 80:
        _fail(f"{what} is too long")
    return v


def _check_origin(v: Any) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        _fail("origin_tl_frames must be an integer")
    if abs(v) > (1 << 30):
        _fail("origin_tl_frames out of range")
    return v


def validate_state(state: Any) -> dict[str, Any]:
    """Validate the persisted-shape animation state end-to-end.

    Hard failures: malformed structure, unknown param/time-domain,
    invalid static/keyframe values or ordering, duplicate channel or
    keyframe identities, duplicate params, empty/oversized ids.
    Returns the normalized channel list.
    """
    if not isinstance(state, dict):
        _fail("animation state must be an object")
    ver = state.get("version", PERSIST_VERSION)
    if not isinstance(ver, int) or isinstance(ver, bool) or ver < 1 \
            or ver > PERSIST_VERSION:
        _fail(f"unsupported animation state version {ver!r}")
    channels = state.get("channels")
    if not isinstance(channels, list):
        _fail("animation state channels must be a list")
    if len(channels) > len(A.PARAMS):
        _fail(f"at most {len(A.PARAMS)} channels per clip")
    seen_params: set[str] = set()
    seen_ch_ids: set[str] = set()
    out: list[dict] = []
    for i, chd in enumerate(channels):
        if not isinstance(chd, dict):
            _fail("channel entry must be an object")
        if "enabled" in chd and not isinstance(chd["enabled"], bool):
            _fail(f"channel {i}: enabled must be a boolean")
        if not isinstance(chd.get("keys", []), list):
            _fail(f"channel {i}: keys must be a list")
        try:
            ch = A.Channel(
                param=chd.get("param"),
                time_domain=chd.get("time_domain", "clip_local"),
                enabled=bool(chd.get("enabled", True)),
                static_value=chd.get("static_value"),
                id=chd.get("id"),
                keys=tuple(_key_from_json(k)
                           for k in chd.get("keys", [])))
        except A.AnimError as exc:
            _fail(f"channel {i}: {exc}")
        if ch.param in seen_params:
            _fail(f"duplicate channel for parameter '{ch.param}'")
        seen_params.add(ch.param)
        ch_id = _check_id(chd.get("id") or new_id(), "channel id")
        if ch_id in seen_ch_ids:
            _fail(f"duplicate channel id '{ch_id}'")
        seen_ch_ids.add(ch_id)
        seen_key_ids: set[str] = set()
        keys = []
        for k, kd in zip(ch.keys, chd.get("keys", [])):
            kid = _check_id(kd.get("id") or new_id(), "keyframe id")
            if kid in seen_key_ids:
                _fail(f"duplicate keyframe id '{kid}'")
            seen_key_ids.add(kid)
            keys.append(A.Keyframe(frame=k.frame, value=k.value,
                                   interp=k.interp, curve=k.curve,
                                   id=kid))
        out.append({
            "channel": A.Channel(
                param=ch.param, time_domain=ch.time_domain,
                enabled=ch.enabled, static_value=ch.static_value,
                id=ch_id, keys=tuple(keys)),
            "origin_tl_frames": _check_origin(
                chd.get("origin_tl_frames", 0))})
    return {"version": PERSIST_VERSION, "channels": out}


# ---------- write path ----------

def set_clip_animation(session: Session, clip: TimelineClip,
                       state: Any) -> None:
    """Replace the clip's animation state atomically — the internal
    service the governed I3 command surface will call. ``state`` is
    the persisted shape ({version, channels:[...]}); absent/empty
    clears the clip's animation."""
    norm = validate_state(state or {"channels": []})
    session.execute(
        delete(AnimChannel).where(AnimChannel.clip_id == clip.id))
    for chd in norm["channels"]:
        session.add(_channel_to_row(
            clip.project_id, clip.id, chd["channel"],
            chd["origin_tl_frames"]))
    session.flush()


def delete_clip_animation(session: Session, clip_id: str) -> None:
    session.execute(delete(AnimChannel).where(
        AnimChannel.clip_id == clip_id))


# ---------- evaluation ----------

def eval_clip_transform(session: Session, clip: TimelineClip,
                        tl_fps: Fraction, clip_local_frame: int
                        ) -> dict[str, float]:
    """All transform params at a clip-local TIMELINE frame.

    ``clip_local`` channels evaluate at ``frame - origin``; a
    ``source_content`` channel evaluates at the source frame the
    clip-local position maps to (integral required — fractional
    source positions refuse honestly rather than quantize silently).
    Other domains resolve to their static/default values at this
    boundary (no I2 operation produces them)."""
    if (isinstance(clip_local_frame, bool)
            or not isinstance(clip_local_frame, int)
            or clip_local_frame < 0):
        _fail("clip_local_frame must be a non-negative integer")
    out = dict(A.NEUTRAL)
    src_fps = Fraction(clip.src_fps_num, clip.src_fps_den)
    for param, (ch, origin) in load_clip_animation(
            session, clip.id).items():
        if ch.time_domain == "clip_local":
            # Negative frames (positive origin) clamp to the channel's
            # first-key value inside evaluate — the leading hold.
            out[param] = A.evaluate(ch, clip_local_frame - origin)
        elif ch.time_domain == "source_content":
            cl = Fraction(clip_local_frame)
            sf = Fraction(clip.in_frame) + cl * src_fps / tl_fps
            if sf.denominator != 1:
                _fail(
                    f"{param}: clip-local frame {clip_local_frame} maps "
                    f"to a fractional source frame — quantize at the "
                    f"render boundary instead")
            out[param] = A.evaluate(ch, int(sf))
        else:
            # Reserved domains: no operational mapping — the static
            # value is the only defined contribution at this boundary.
            out[param] = (ch.static_value
                          if ch.static_value is not None
                          else A.PARAMS[ch.param].default)
    return out


# ---------- lifecycle hooks (called from domain.timeline) ----------

def _as_int(f: Fraction) -> int | None:
    return int(f) if f.denominator == 1 else None


def _stamp_key_ids(ch: A.Channel) -> A.Channel:
    """The I1 contract inserts boundary keys without ids — the
    persistence layer gives every stored key a stable identity."""
    if all(k.id for k in ch.keys):
        return ch
    return A.Channel(
        param=ch.param, time_domain=ch.time_domain, enabled=ch.enabled,
        static_value=ch.static_value, id=ch.id, keys=tuple(
            A.Keyframe(frame=k.frame, value=k.value, interp=k.interp,
                       curve=k.curve, id=k.id or new_id())
            for k in ch.keys))


def on_trim(session: Session, tl_fps: Fraction, clip: TimelineClip,
            *, new_in: int, new_out: int) -> None:
    """Persist a trim's retained-interval semantics per channel.

    Keys are never rewritten. For ``clip_local`` channels the retained
    interval is the clip's post-trim footprint ``[0, extent)`` —
    clip-local coordinates are anchored at the clip's timeline start,
    which a trim never moves (IA-R02), so the in-edge lands at channel
    frame ``-origin`` and the out-edge at ``extent - origin``. For
    ``source_content`` channels the retained interval is the kept
    source range ``[new_in, new_out)`` verbatim. Fractional edges
    (mixed-rate grids) and edges at/below channel frame 0 insert no
    boundary key — all keys are retained, so evaluation stays exact
    regardless.
    """
    src_fps = Fraction(clip.src_fps_num, clip.src_fps_den)
    new_extent = Fraction(new_out - new_in) * tl_fps / src_fps
    for row in list_clip_rows(session, clip.id):
        ch = _row_to_channel(row)
        if ch.time_domain == "clip_local":
            in_f = _as_int(Fraction(-row.origin_tl_frames))
            out_f = _as_int(new_extent - row.origin_tl_frames)
        elif ch.time_domain == "source_content":
            in_f, out_f = new_in, new_out
        else:
            continue
        new_ch = A.trim_channel(
            ch, in_f if in_f is not None and in_f > 0 else None,
            out_f if out_f is not None and out_f > 0 else None)
        row.keys_json = _channel_to_keys_json(_stamp_key_ids(new_ch))
    session.flush()


def on_split(session: Session, clip: TimelineClip, right: TimelineClip,
             tl_fps: Fraction, *, at_tl: int, src_at: int) -> None:
    """Persist a split per channel — both fragments keep ALL original
    keys plus the boundary key the I1 contract inserts.

    The right fragment is a new clip: clip_local channels keep the
    original coordinate space via ``origin_tl_frames - cut_off`` so
    stored frames are never rewritten; source_content channels anchor
    through the fragment's own in_frame. Right-fragment rows get new
    channel and keyframe identities.
    """
    cut_off = at_tl - clip.start_frames
    for row in list_clip_rows(session, clip.id):
        ch = _row_to_channel(row)
        if ch.time_domain == "clip_local":
            # The boundary's clip-local position is cut_off; in the
            # channel's own frames it sits at cut_off - origin (a
            # channel frame k renders at clip-local k + origin). A
            # boundary at/below channel frame 0 needs no split — the
            # left fragment evaluates the leading hold and the right
            # keeps the full channel at its inherited origin.
            at_chan = cut_off - row.origin_tl_frames
            if at_chan > 0:
                left, right_ch = A.split_channel(
                    ch, at_chan, right_id=new_id())
            else:
                left = ch
                right_ch = A.duplicate_channel(ch, new_id=new_id())
            right_origin = row.origin_tl_frames - cut_off
        elif ch.time_domain == "source_content":
            left, right_ch = A.split_channel(
                ch, src_at, right_id=new_id())
            right_origin = 0
        else:
            left, right_ch = ch, A.duplicate_channel(
                ch, new_id=new_id())
            right_origin = 0
        # Right-fragment keys are semantically new rows — assign fresh
        # identities while preserving every stored frame/value/interp.
        right_ch = A.Channel(
            param=right_ch.param, time_domain=right_ch.time_domain,
            enabled=right_ch.enabled, static_value=right_ch.static_value,
            id=right_ch.id, keys=tuple(
                A.Keyframe(frame=k.frame, value=k.value,
                           interp=k.interp, curve=k.curve, id=new_id())
                for k in right_ch.keys))
        row.keys_json = _channel_to_keys_json(_stamp_key_ids(left))
        session.add(_channel_to_row(
            clip.project_id, right.id, right_ch, right_origin))
    session.flush()


def copy_clip_animation(session: Session, project_id: str,
                        src_clip_id: str, dst_clip_id: str) -> None:
    """Identity-creating copy for clip/timeline/project duplication —
    new channel and keyframe ids, identical geometry/keys/origin."""
    for row in list_clip_rows(session, src_clip_id):
        ch = _row_to_channel(row)
        dup = A.Channel(
            param=ch.param, time_domain=ch.time_domain,
            enabled=ch.enabled, static_value=ch.static_value, id=new_id(),
            keys=tuple(A.Keyframe(frame=k.frame, value=k.value,
                                  interp=k.interp, curve=k.curve,
                                  id=new_id())
                       for k in ch.keys))
        session.add(_channel_to_row(
            project_id, dst_clip_id, dup, row.origin_tl_frames))
    session.flush()


# ---------- I3 governed editing operations ----------
#
# The UCC command surface never mutates channel rows directly: every
# authorized operation is staged on an in-memory copy of the clip's
# persisted state ({version, channels:[{id, param, time_domain,
# enabled, static_value, origin_tl_frames, keys:[{id, frame, value,
# interp, curve?}]}]) by ``plan_ops``, which applies the operations in
# declared order, validates end-to-end and returns the proposed new
# state plus a structured effect per operation. The preview path runs
# the identical planner and discards the states (non-mutating); the
# commit path writes each touched clip once via ``set_clip_animation``
# and lets the caller push one coherent timeline revision — so an
# individual command and a ``timeline.anim.batch`` element share the
# exact same semantics.

# The operations timeline.anim.batch may contain — the eight
# foundational I3 operations plus the AVEP-2-I1 curve operation.
OP_NAMES = ("transform.set", "transform.reset",
            "anim.set", "anim.delete", "anim.move",
            "anim.enable", "anim.reset", "anim.interp",
            "anim.curve", "anim.transform", "anim.preset_apply")

# Bounded batch envelope — a smaller existing command-payload limit
# would take precedence; none exists today.
BATCH_MAX_OPS = 128

# Domains a request may express ``frame`` in. Omitted, the request
# frame uses the channel's declared-domain semantic (displayed
# clip-local frame / absolute source frame). "channel" is the stored
# channel frame verbatim — the escape hatch for addressing retained
# out-of-visible-range keys by coordinate.
FRAME_DOMAINS = ("clip_local", "source_content", "channel")

# Op-level field whitelist — anything else in an operation is rejected
# as an unknown payload field (envelope keys live on the command).
_OP_FIELDS: dict[str, frozenset] = {
    "transform.set": frozenset({"op", "clip_id", "values"}),
    "transform.reset": frozenset({"op", "clip_id", "params"}),
    "anim.set": frozenset({"op", "clip_id", "param", "channel_id",
                           "key_id", "frame", "frame_domain", "value",
                           "interp", "curve", "replace"}),
    "anim.delete": frozenset({"op", "clip_id", "param", "channel_id",
                              "key_id"}),
    "anim.move": frozenset({"op", "clip_id", "param", "channel_id",
                            "key_id", "frame", "frame_domain", "value",
                            "interp", "curve", "replace"}),
    "anim.enable": frozenset({"op", "clip_id", "param", "channel_id",
                              "enabled"}),
    "anim.reset": frozenset({"op", "clip_id", "param", "channel_id",
                             "clear_keys", "reset_static",
                             "remove_channel"}),
    "anim.interp": frozenset({"op", "clip_id", "param", "channel_id",
                              "key_id", "interp"}),
    # AVEP-2-I1 — per-endpoint tangent editing, easing application,
    # linkage and reset on a key's curve metadata.
    "anim.curve": frozenset({"op", "clip_id", "param", "channel_id",
                             "key_id", "in", "out", "easing", "link",
                             "reset"}),
    # AVEP-2-I3 — one governed advanced-operation contract: the six
    # keyframe-transform families (scale/reverse/stagger/distribute/
    # ripple/paste) planned as FINAL simultaneous per-channel
    # arrangements — sequential anim.move batches cannot express
    # them (intermediate-position collisions). Bounded by
    # anim_transform.TRANSFORM_MAX_KEYS.
    "anim.transform": frozenset({
        "op", "clip_id", "family", "targets", "factor", "pivot",
        "rounding", "interval", "direction", "start", "delta",
        "include_subsequent", "at_frame", "frame_domain", "data",
        "map", "replace"}),
    # AVEP-2-I4 — governed preset application: the request names a
    # library identity + parameters; normalize (anim_presets, needs
    # session+timeline) compiles the validated template to a versioned
    # clipboard payload staged through the I3 paste machinery.
    "anim.preset_apply": frozenset({
        "op", "clip_id", "preset_id", "at_frame", "frame_domain",
        "duration", "intensity", "direction", "rounding", "replace",
        "map", "params", "exclude_params", "preset_revision"}),
}


def _op_str(v: Any, name: str) -> str:
    if not isinstance(v, str) or not v:
        _fail(f"{name} must be a non-empty string")
    return v


def _op_int(v: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        _fail(f"{name} must be an integer")
    if not (lo <= v <= hi):
        _fail(f"{name} must be {lo}..{hi}")
    return v


def _op_bool(v: Any, name: str) -> bool:
    if not isinstance(v, bool):
        _fail(f"{name} must be a boolean")
    return v


def _op_param_target(raw: dict, *, required: bool) -> tuple:
    """Channel-scoped targeting: ``param`` and/or ``channel_id``; when
    both are present their consistency is verified against the resolved
    channel in _find_channel. A bare keyframe id is never accepted as a
    channel target."""
    param = raw.get("param")
    channel_id = raw.get("channel_id")
    if param is not None:
        param = _op_str(param, "param")
        if param not in A.PARAMS:
            _fail(f"unknown parameter '{param}'")
    if channel_id is not None:
        channel_id = _op_str(channel_id, "channel_id")
    if required and param is None and channel_id is None:
        _fail("param or channel_id is required")
    return param, channel_id


def _op_interp(v: Any, name: str = "interp") -> str:
    if v not in A.INTERP_MODES:
        _fail(f"{name} must be one of "
              + ", ".join(A.INTERP_MODES))
    return v


def _op_frame_domain(v: Any) -> str:
    if v not in FRAME_DOMAINS:
        _fail("frame_domain must be one of "
              + ", ".join(FRAME_DOMAINS))
    return v


def _op_curve(v: Any, name: str = "curve") -> dict:
    """Staged ``curve`` metadata — the identical structural rules the
    persisted contract enforces (A.check_curve_dict)."""
    try:
        return A.check_curve_dict(v)
    except A.AnimError as exc:
        _fail(str(exc))


def _op_tangent_side(v: Any, name: str) -> dict:
    """One ``in``/``out`` operand of anim.curve — {mode?, s?, w?}.
    ``unified`` is never authored side-by-side here (linkage is the
    pairwise ``link`` operation)."""
    if not isinstance(v, dict):
        _fail(f"{name} must be an object")
    extra = set(v) - {"mode", "s", "w"}
    if extra:
        _fail(f"{name}: unknown field(s) " + ", ".join(sorted(extra)))
    o: dict[str, Any] = {}
    if "mode" in v:
        if v["mode"] not in A.TANGENT_MODES:
            _fail(f"{name}.mode must be one of "
                  + ", ".join(A.TANGENT_MODES))
        if v["mode"] == "unified":
            _fail(f"{name}.mode 'unified' is applied pairwise — "
                  "use link instead")
        o["mode"] = v["mode"]
    if "s" in v:
        o["s"] = _finite(v["s"])
    if "w" in v:
        w = _finite(v["w"])
        if not 0.0 <= w <= 1.0:
            _fail(f"{name}.w must be in [0,1] — the handle would "
                  "cross the segment endpoint")
        o["w"] = w
    if not o:
        _fail(f"{name}: no tangent fields to apply")
    return o


def _normalize_op(raw: Any, idx: int) -> dict:
    """Envelope + field validation for one staged operation."""
    if not isinstance(raw, dict):
        _fail(f"operation {idx} must be an object")
    name = raw.get("op")
    if name not in OP_NAMES:
        _fail(f"operation {idx}: unknown operation '{name}'")
    if name == "anim.transform":
        # AVEP-2-I3 — family-specific envelope + parameter shape is
        # owned by the shared advanced-operation planner module.
        from app.domain import anim_transform
        return anim_transform.normalize(raw, idx)
    extra = set(raw) - _OP_FIELDS[name]
    if extra:
        _fail(f"operation {idx}: unknown field(s) "
              + ", ".join(sorted(extra)))
    o: dict[str, Any] = {
        "op": name,
        "clip_id": _op_str(raw.get("clip_id"), "clip_id")}
    if name == "transform.set":
        values = raw.get("values")
        if not isinstance(values, dict) or not values:
            _fail("values must be a non-empty object")
        try:
            o["values"] = A.validate_params(values)
        except A.AnimError as exc:
            _fail(str(exc))
        return o
    if name == "transform.reset":
        params = raw.get("params")
        if not isinstance(params, list) or not params:
            _fail("params must be a non-empty list")
        o["params"] = [_op_str(p, "param") for p in params]
        for p in o["params"]:
            if p not in A.PARAMS:
                _fail(f"unknown parameter '{p}'")
        if len(set(o["params"])) != len(o["params"]):
            _fail("params contains duplicates")
        return o
    param, channel_id = _op_param_target(raw, required=True)
    o["param"], o["channel_id"] = param, channel_id
    if name == "anim.set":
        o["key_id"] = (None if raw.get("key_id") is None
                       else _op_str(raw["key_id"], "key_id"))
        if "frame" in raw:
            o["frame"] = _op_int(raw["frame"], "frame", 0, 1 << 30)
        o["frame_domain"] = (_op_frame_domain(raw["frame_domain"])
                             if raw.get("frame_domain") is not None
                             else None)
        if "value" in raw:
            try:
                o["value"] = A.validate_params({param: raw["value"]})[
                    param] if param is not None else _finite(raw["value"])
            except A.AnimError as exc:
                _fail(str(exc))
        if raw.get("interp") is not None:
            o["interp"] = _op_interp(raw["interp"])
        if raw.get("curve") is not None:
            o["curve"] = _op_curve(raw["curve"])
        o["replace"] = (bool(raw["replace"])
                        if isinstance(raw.get("replace"), bool)
                        else raw.get("replace"))
        if o["replace"] is not None and not isinstance(o["replace"], bool):
            _fail("replace must be a boolean")
        if o["key_id"] is None:
            if "frame" not in o or "value" not in o:
                _fail("anim.set without key_id requires frame and value")
            if param is None:
                _fail("anim.set without key_id requires param")
        elif "frame" not in o and "value" not in o \
                and "interp" not in o and "curve" not in o:
            _fail("anim.set with key_id must change frame, value, "
                  "interp or curve")
        return o
    if name == "anim.delete":
        o["key_id"] = _op_str(raw.get("key_id"), "key_id")
        return o
    if name == "anim.move":
        o["key_id"] = _op_str(raw.get("key_id"), "key_id")
        o["frame"] = _op_int(raw.get("frame"), "frame", 0, 1 << 30)
        o["frame_domain"] = (_op_frame_domain(raw["frame_domain"])
                             if raw.get("frame_domain") is not None
                             else None)
        if "value" in raw:
            try:
                o["value"] = A.validate_params({param: raw["value"]})[
                    param] if param is not None else _finite(raw["value"])
            except A.AnimError as exc:
                _fail(str(exc))
        if raw.get("interp") is not None:
            o["interp"] = _op_interp(raw["interp"])
        if raw.get("curve") is not None:
            o["curve"] = _op_curve(raw["curve"])
        o["replace"] = raw.get("replace")
        if o["replace"] is not None and not isinstance(o["replace"], bool):
            _fail("replace must be a boolean")
        return o
    if name == "anim.enable":
        o["enabled"] = _op_bool(raw.get("enabled"), "enabled")
        return o
    if name == "anim.reset":
        for f in ("clear_keys", "reset_static", "remove_channel"):
            if raw.get(f) is not None:
                o[f] = _op_bool(raw[f], f)
        return o
    if name == "anim.interp":
        o["interp"] = _op_interp(raw.get("interp"))
        if raw.get("key_id") is not None:
            o["key_id"] = _op_str(raw["key_id"], "key_id")
        return o
    if name == "anim.curve":
        o["key_id"] = _op_str(raw.get("key_id"), "key_id")
        if raw.get("in") is not None:
            o["in"] = _op_tangent_side(raw["in"], "in")
        if raw.get("out") is not None:
            o["out"] = _op_tangent_side(raw["out"], "out")
        if raw.get("easing") is not None:
            e = _op_str(raw["easing"], "easing")
            if e not in A.EASINGS:
                _fail("easing must be one of "
                      + ", ".join(sorted(A.EASINGS)))
            o["easing"] = e
        for f in ("reset", "link"):
            if raw.get(f) is not None:
                o[f] = _op_bool(raw[f], f)
        n_actions = sum(1 for f in ("easing", "reset", "link")
                        if f in o)
        if n_actions > 1 or (n_actions and ("in" in o or "out" in o)):
            _fail("anim.curve takes exactly one action — in/out side "
                  "edits, easing, link or reset")
        if n_actions == 0 and "in" not in o and "out" not in o:
            _fail("anim.curve requires an action — in/out, easing, "
                  "link or reset")
        return o
    return o


def _finite(v: Any) -> float:
    try:
        return A._finite_number(v, "value")
    except A.AnimError as exc:
        _fail(str(exc))


def _find_channel(state: dict, param: str | None,
                  channel_id: str | None) -> dict | None:
    ch = None
    for chd in state["channels"]:
        if channel_id is not None and chd["id"] == channel_id:
            ch = chd
            break
        if channel_id is None and chd["param"] == param:
            ch = chd
            break
    if ch is not None and param is not None and ch["param"] != param:
        _fail(f"channel '{channel_id}' is the '{ch['param']}' channel, "
              f"not '{param}' — conflicting targets")
    return ch


def _ensure_channel(state: dict, param: str,
                    time_domain: str = "clip_local") -> dict:
    ch = _find_channel(state, param, None)
    if ch is None:
        ch = {"id": None, "param": param, "time_domain": time_domain,
              "enabled": True, "static_value": None,
              "origin_tl_frames": 0, "keys": []}
        state["channels"].append(ch)
        state["channels"].sort(key=lambda c: c["param"])
    return ch


def _resolve_frame(clip: TimelineClip, tl_fps: Fraction, chd: dict,
                   frame: int, frame_domain: str | None) -> int:
    """Map a request frame to the channel's stored frame.

    The default interpretation (``frame_domain`` omitted) is the
    channel's declared-domain SEMANTIC: for a ``clip_local`` channel
    the request frame is the displayed clip-local frame and the stored
    frame is ``g - origin`` (a split fragment's negative origin lands
    it back in the original coordinate space — the displayed frame is
    NOT the stored frame); for a ``source_content`` channel it is the
    absolute source frame. Explicit ``frame_domain`` values convert:
    "clip_local" is the displayed frame, "source_content" an absolute
    source frame, "channel" the stored frame verbatim. Cross-domain
    mappings must land integral or the edit refuses — no silent
    quantization. Reserved channel domains are refused — only
    clip_local and source_content are operational (I2's boundary).
    """
    dom = chd["time_domain"]
    if frame_domain == "channel":
        if dom not in _OPERATIONAL_DOMAINS:
            _fail(f"channel '{chd.get('id')}' uses reserved time domain "
                  f"'{dom}' — editing it is not supported")
        return frame
    effective = frame_domain or dom
    if effective == "clip_local":
        if dom == "clip_local":
            stored = frame - chd["origin_tl_frames"]
            if stored < 0:
                _fail(f"clip-local frame {frame} resolves to channel "
                      f"frame {stored} (< 0)")
            return stored
        if dom == "source_content":
            src_fps = Fraction(clip.src_fps_num, clip.src_fps_den)
            sf = (Fraction(clip.in_frame)
                  + Fraction(frame) * src_fps / tl_fps)
            if sf.denominator != 1:
                _fail(f"clip-local frame {frame} maps to fractional "
                      f"source frame {sf} — quantize at a render "
                      f"boundary instead")
            return int(sf)
        _fail(f"channel uses reserved time domain '{dom}' — editing it "
              "is not supported")
    if effective == "source_content":
        if dom == "source_content":
            return frame
        if dom == "clip_local":
            src_fps = Fraction(clip.src_fps_num, clip.src_fps_den)
            cl = Fraction(frame - clip.in_frame) * tl_fps / src_fps
            if cl.denominator != 1:
                _fail(f"source frame {frame} maps to fractional "
                      f"clip-local frame {cl} — quantize at a render "
                      f"boundary instead")
            stored = int(cl) - chd["origin_tl_frames"]
            if stored < 0:
                _fail(f"source frame {frame} resolves to channel "
                      f"frame {stored} (< 0)")
            return stored
        _fail(f"channel uses reserved time domain '{dom}' — editing it "
              "is not supported")
    _fail(f"unsupported frame domain '{effective}'")


def _find_key(chd: dict, key_id: str) -> dict | None:
    for k in chd["keys"]:
        if k.get("id") == key_id:
            return k
    return None


def _contract_keys(chd: dict) -> tuple[A.Keyframe, ...]:
    return tuple(A.Keyframe(frame=k["frame"], value=k["value"],
                            interp=k.get("interp", "linear"),
                            curve=k.get("curve"), id=k.get("id"))
                 for k in chd["keys"])


def _validate_staged_channel(chd: dict) -> None:
    """End-to-end contract check on the staged channel — every mutating
    op runs it, so a staged curve/segment violation refuses at preview
    with the actionable message, never surfaces only at commit."""
    try:
        A.Channel(param=chd["param"], time_domain=chd["time_domain"],
                  enabled=chd["enabled"],
                  static_value=chd["static_value"], id=chd["id"],
                  keys=_contract_keys(chd))
    except A.AnimError as exc:
        _fail(f"{chd['param']}: {exc}")


def _derived_tangents(chd: dict) -> dict[tuple, tuple[float, float]]:
    """{(key-position, side): resolved (s,w)} for DERIVED-mode tangent
    sides that shape a bezier segment — the live automatic-tangent
    state a neighbor edit can recompute (flat is constant, excluded)."""
    keys = _contract_keys(chd)
    out: dict[tuple, tuple[float, float]] = {}
    for i, k in enumerate(chd["keys"]):
        for side in ("in", "out"):
            active = (keys[i].interp == "bezier" if side == "out"
                      else i > 0 and keys[i - 1].interp == "bezier")
            if not active:
                continue
            mode = A.curve_side(keys[i], side).get("mode", "auto")
            if mode in ("auto", "linear"):
                out[(i, side)] = A.resolve_tangent(keys, i, side)
    return out


def _tangent_recompute(pre: dict, post: dict, chd: dict) -> list[dict]:
    """Before/after report of derived-tangent recomputation caused by
    the staged mutation — included in the governed proposal so an
    automatic change is never silent."""
    keys = chd["keys"]
    out = []
    for (i, side), after in post.items():
        before = pre.get((i, side))
        if before != after:
            out.append({"key_id": keys[i].get("id"), "side": side,
                        "before": (None if before is None else
                                   {"s": before[0], "w": before[1]}),
                        "after": {"s": after[0], "w": after[1]}})
    return out


def _stage_op(state: dict, clip: TimelineClip, tl_fps: Fraction,
              o: dict) -> dict:
    """Apply one normalized op to the staged persisted-shape ``state``
    and return its structured effect for preview/audit."""
    name = o["op"]
    eff: dict[str, Any] = {"op": name, "clip_id": clip.id}

    if name in ("transform.set", "transform.reset"):
        changes = []
        if name == "transform.set":
            for param, value in o["values"].items():
                ch = _ensure_channel(state, param)
                before = ch["static_value"]
                ch["static_value"] = value
                animated = bool(ch["enabled"] and ch["keys"])
                entry = {"param": param, "channel_id": ch["id"],
                         "before": before, "after": value,
                         "channel_created": ch["id"] is None,
                         "static_only": not animated}
                if animated:
                    entry["note"] = (
                        "channel is animated — the value updates the "
                        "static fallback; evaluated output stays driven "
                        "by keyframes")
                changes.append(entry)
        else:
            for param in o["params"]:
                ch = _find_channel(state, param, None)
                if ch is None:
                    changes.append({"param": param, "channel_id": None,
                                    "before": None, "after": None,
                                    "note": "no channel — parameter is "
                                            "already neutral"})
                    continue
                before = ch["static_value"]
                ch["static_value"] = None
                changes.append({"param": param, "channel_id": ch["id"],
                                "before": before,
                                "after": A.PARAMS[param].default,
                                "note": "static fallback restored to "
                                        "the qualified neutral value"})
        eff.update(action=name, changes=changes)
        return eff

    if name == "anim.transform":
        # AVEP-2-I3 — clip-level multi-channel op: the shared planner
        # computes every target channel's final arrangement.
        from app.domain import anim_transform
        return anim_transform.apply(state, clip, tl_fps, o)

    if name == "anim.preset_apply":
        # AVEP-2-I4 — compiled preset payload staged through the same
        # I3 paste-family machinery (the normalized op already carries
        # the resolved definition's rendered channels).
        from app.domain import anim_presets
        return anim_presets.apply(state, clip, tl_fps, o)

    ch = _find_channel(state, o.get("param"), o["channel_id"])
    if ch is None:
        if name == "anim.set" and o["key_id"] is None:
            # Channel creation is part of first-keyframe authoring.
            dom = ("source_content"
                   if o.get("frame_domain") == "source_content"
                   else "clip_local")
            ch = _ensure_channel(state, o["param"], dom)
        else:
            _fail(f"channel not found on clip '{clip.id}' for "
                  + (f"channel_id '{o['channel_id']}'"
                     if o["channel_id"] else f"param '{o['param']}'"))
    eff["channel_id"] = ch["id"]
    eff["param"] = ch["param"]
    pre_tan = _derived_tangents(ch)

    def _finish() -> dict:
        """Post-mutation invariants: staged channel revalidates
        end-to-end (preview shows the real refusal) and any derived
        tangent recomputation caused by the edit is reported."""
        _validate_staged_channel(ch)
        rec = _tangent_recompute(pre_tan, _derived_tangents(ch), ch)
        if rec:
            eff["auto_recomputed"] = rec
        return eff

    if "value" in o:
        # Range-check the staged value against the RESOLVED channel's
        # param — targeting by channel_id alone skips the param-bound
        # check in _normalize_op.
        try:
            o["value"] = A.validate_params(
                {ch["param"]: o["value"]})[ch["param"]]
        except A.AnimError as exc:
            _fail(str(exc))

    def _resolved(frame, domain):
        try:
            return _resolve_frame(clip, tl_fps, ch, frame, domain)
        except AnimStoreError:
            raise
        except A.AnimError as exc:
            _fail(str(exc))

    if name == "anim.set":
        if o["key_id"] is not None:
            key = _find_key(ch, o["key_id"])
            if key is None:
                _fail(f"keyframe '{o['key_id']}' not found on channel "
                      f"'{ch['id']}'")
            before = dict(key)
            if "frame" in o:
                new_f = _resolved(o["frame"], o.get("frame_domain"))
                displaced = None
                if new_f != key["frame"]:
                    other = next((k for k in ch["keys"]
                                  if k is not key and k["frame"] == new_f),
                                 None)
                    if other is not None:
                        if not o.get("replace"):
                            _fail(f"keyframe collision at channel frame "
                                  f"{new_f} — pass replace=true to "
                                  f"displace '{other.get('id')}'")
                        ch["keys"].remove(other)
                        displaced = other.get("id")
                key["frame"] = new_f
                eff["displaced_key_id"] = displaced
            if "value" in o:
                key["value"] = o["value"]
            if "interp" in o:
                key["interp"] = o["interp"]
            if "curve" in o:
                key["curve"] = o["curve"]
            ch["keys"].sort(key=lambda k: k["frame"])
            eff.update(action="update_key", key_id=key["id"],
                       resolved_frame=key["frame"],
                       resolved_frame_domain=ch["time_domain"],
                       before=before, after=dict(key))
            return _finish()
        stored = _resolved(o["frame"], o.get("frame_domain"))
        displaced = None
        existing = next((k for k in ch["keys"] if k["frame"] == stored),
                        None)
        if existing is not None:
            if not o.get("replace"):
                _fail(f"keyframe collision at channel frame {stored} "
                      f"— pass replace=true to displace "
                      f"'{existing.get('id')}'")
            ch["keys"].remove(existing)
            displaced = existing.get("id")
        key = {"frame": stored, "value": o["value"],
               "interp": o.get("interp", "linear")}
        if "curve" in o:
            key["curve"] = o["curve"]
        ch["keys"].append(key)
        ch["keys"].sort(key=lambda k: k["frame"])
        eff.update(action="create_key",
                   # Identity is generated at write time — the preview
                   # reports a provisional reference, never a fake id.
                   key_id=None, provisional_key=True,
                   resolved_frame=stored,
                   resolved_frame_domain=ch["time_domain"],
                   displaced_key_id=displaced,
                   after={"frame": stored, "value": o["value"],
                          "interp": key["interp"],
                          **({"curve": key["curve"]}
                             if "curve" in key else {})})
        return _finish()

    if name == "anim.delete":
        key = _find_key(ch, o["key_id"])
        if key is None:
            _fail(f"keyframe '{o['key_id']}' not found on channel "
                  f"'{ch['id']}'")
        ch["keys"].remove(key)
        eff.update(action="delete_key", key_id=o["key_id"],
                   destructive=True, before=dict(key),
                   after={"key_count": len(ch["keys"]),
                          "static_value": ch["static_value"]})
        return _finish()

    if name == "anim.move":
        key = _find_key(ch, o["key_id"])
        if key is None:
            _fail(f"keyframe '{o['key_id']}' not found on channel "
                  f"'{ch['id']}'")
        stored = _resolved(o["frame"], o.get("frame_domain"))
        before = dict(key)
        displaced = None
        if stored != key["frame"]:
            other = next((k for k in ch["keys"]
                          if k is not key and k["frame"] == stored), None)
            if other is not None:
                if not o.get("replace"):
                    _fail(f"keyframe collision at channel frame "
                          f"{stored} — pass replace=true to displace "
                          f"'{other.get('id')}'")
                ch["keys"].remove(other)
                displaced = other.get("id")
        key["frame"] = stored
        if "value" in o:
            key["value"] = o["value"]
        if "interp" in o:
            key["interp"] = o["interp"]
        if "curve" in o:
            key["curve"] = o["curve"]
        ch["keys"].sort(key=lambda k: k["frame"])
        eff.update(action="move_key", key_id=key["id"],
                   resolved_frame=stored,
                   resolved_frame_domain=ch["time_domain"],
                   displaced_key_id=displaced,
                   before=before, after=dict(key))
        return _finish()

    if name == "anim.enable":
        before = ch["enabled"]
        ch["enabled"] = o["enabled"]
        eff.update(action="enable_channel", before=before,
                   after=o["enabled"],
                   note=("channel disabled — static fallback applies"
                         if not o["enabled"]
                         else "channel enabled — keyframe evaluation "
                              "resumes"))
        return _finish()

    if name == "anim.reset":
        clear = o.get("clear_keys", True)
        reset_static = o.get("reset_static", False)
        remove = o.get("remove_channel", False)
        before = {"keys": len(ch["keys"]),
                  "static_value": ch["static_value"],
                  "enabled": ch["enabled"]}
        if remove:
            state["channels"].remove(ch)
            eff.update(action="remove_channel", destructive=True,
                       removed_keyframes=before["keys"], before=before,
                       after=None)
            return _finish()
        if clear:
            ch["keys"] = []
        if reset_static:
            ch["static_value"] = None
        eff.update(action="reset_channel", destructive=bool(clear),
                   removed_keyframes=(before["keys"] if clear else 0),
                   before=before,
                   after={"keys": len(ch["keys"]),
                          "static_value": (
                              A.PARAMS[ch["param"]].default
                              if reset_static else ch["static_value"]),
                          "enabled": ch["enabled"]})
        return _finish()

    if name == "anim.interp":
        if o.get("key_id") is not None:
            key = _find_key(ch, o["key_id"])
            if key is None:
                _fail(f"keyframe '{o['key_id']}' not found on channel "
                      f"'{ch['id']}'")
            before = key["interp"]
            key["interp"] = o["interp"]
            eff.update(action="set_interp", key_id=o["key_id"],
                       scope="key", before=before, after=o["interp"],
                       **({"note": "segment now uses automatic "
                                   "tangents — customize via anim.curve"}
                          if o["interp"] == "bezier" else {}))
            return _finish()
        if not ch["keys"]:
            _fail("channel has no keyframes to re-interpolate")
        before = sorted({k["interp"] for k in ch["keys"]})
        for k in ch["keys"]:
            k["interp"] = o["interp"]
        eff.update(action="set_interp", scope="channel",
                   affected_keys=len(ch["keys"]),
                   before=before, after=o["interp"],
                   **({"note": "segments now use automatic tangents — "
                               "customize via anim.curve"}
                      if o["interp"] == "bezier" else {}))
        return _finish()

    if name == "anim.curve":
        idx = next(i for i, k in enumerate(ch["keys"])
                   if k.get("id") == o["key_id"]) if any(
                       k.get("id") == o["key_id"]
                       for k in ch["keys"]) else None
        if idx is None:
            _fail(f"keyframe '{o['key_id']}' not found on channel "
                  f"'{ch['id']}'")
        key = ch["keys"][idx]
        keys = _contract_keys(ch)
        before_curve = copy.deepcopy(key.get("curve"))

        def _segs() -> list[dict]:
            """Identities of the segments each side shapes."""
            segs = []
            if idx > 0:
                segs.append({"side": "in",
                             "left_key_id": ch["keys"][idx - 1].get("id"),
                             "right_key_id": key.get("id")})
            if idx + 1 < len(ch["keys"]):
                segs.append({"side": "out",
                             "left_key_id": key.get("id"),
                             "right_key_id": ch["keys"][idx + 1].get("id")})
            return segs

        def _resolved() -> dict:
            ks = _contract_keys(ch)
            return {side: {"s": s, "w": w}
                    for side in ("in", "out")
                    for s, w in (A.resolve_tangent(ks, idx, side),)}

        if o.get("reset"):
            key.pop("curve", None)
            eff.update(action="reset_curve", key_id=key.get("id"),
                       before_curve=before_curve,
                       after_curve=copy.deepcopy(key.get("curve")),
                       affected_segments=_segs(),
                       resolved_tangents=_resolved(),
                       note="tangents return to deterministic "
                            "automatic defaults")
            return _finish()

        if "link" in o:
            if o["link"]:
                # Link: both sides unified, one shared slope — prefer
                # an explicit s operand is not part of link; use the
                # out side's resolved slope (deterministic canonical
                # choice), weights preserved (manual/unified) or the
                # derived default.
                s_link = A.resolve_tangent(keys, idx, "out")[0]
                cur = key.get("curve") or {}
                def _w(sd):
                    m = (sd or {}).get("mode")
                    return (sd["w"] if m in ("manual", "unified")
                            else A.DERIVED_WEIGHT)
                key["curve"] = {
                    "in": {"mode": "unified", "s": s_link,
                           "w": _w(cur.get("in"))},
                    "out": {"mode": "unified", "s": s_link,
                            "w": _w(cur.get("out"))}}
                action = "link_tangent"
            else:
                # Break: each side becomes manual carrying its current
                # resolved (s, w) — identical curve, now independently
                # editable.
                si = A.resolve_tangent(keys, idx, "in")
                so_ = A.resolve_tangent(keys, idx, "out")
                key["curve"] = {
                    "in": {"mode": "manual", "s": si[0], "w": si[1]},
                    "out": {"mode": "manual", "s": so_[0], "w": so_[1]}}
                action = "break_tangent"
            eff.update(action=action, key_id=key.get("id"),
                       before_curve=before_curve,
                       after_curve=copy.deepcopy(key["curve"]),
                       affected_segments=_segs(),
                       resolved_tangents=_resolved())
            return _finish()

        if "easing" in o:
            if idx + 1 >= len(ch["keys"]):
                _fail("easing applies to a leaving segment — "
                      f"keyframe '{o['key_id']}' is the channel's "
                      "last key")
            nxt = ch["keys"][idx + 1]
            so_, si = A.easing_tangents(o["easing"], key["value"],
                                        nxt["value"],
                                        nxt["frame"] - key["frame"])
            nxt_before = copy.deepcopy(nxt.get("curve"))
            key["interp"] = "bezier"
            key["curve"] = {**(key.get("curve") or {}),
                            "out": so_}
            nxt["curve"] = {**(nxt.get("curve") or {}),
                            "in": si}
            eff.update(action="apply_easing", easing=o["easing"],
                       key_id=key.get("id"),
                       affected_segments=[{
                           "side": "out",
                           "left_key_id": key.get("id"),
                           "right_key_id": nxt.get("id")}],
                       before_curve=before_curve,
                       after_curve=copy.deepcopy(key["curve"]),
                       neighbor_key_id=nxt.get("id"),
                       neighbor_before_curve=nxt_before,
                       neighbor_after_curve=copy.deepcopy(
                           nxt["curve"]),
                       resolved_tangents=_resolved())
            return _finish()

        # in/out side edits.
        cur = dict(key.get("curve") or {})
        for side in ("in", "out"):
            if side not in o:
                continue
            spec = o[side]
            prev = dict(cur.get(side) or {"mode": "auto"})
            mode = spec.get("mode", prev["mode"])
            if mode in ("manual", "unified"):
                # Bake: s/w default to the side's resolved values so a
                # derived→manual transition never reshapes the curve.
                rs, rw = A.resolve_tangent(keys, idx, side)
                cur[side] = {
                    "mode": mode,
                    "s": spec.get("s",
                                  prev.get("s", rs)),
                    "w": spec.get("w",
                                  prev.get("w", rw))}
                # Unified linkage: an authored slope propagates to the
                # partner side (weights stay per-side) — reported via
                # after_curve.
                if mode == "unified":
                    other = "out" if side == "in" else "in"
                    if (cur.get(other) or {}).get("mode") == "unified":
                        cur[other] = {"mode": "unified",
                                      "s": cur[side]["s"],
                                      "w": cur[other]["w"]}
            else:
                if "s" in spec or "w" in spec:
                    _fail(f"{side}: s/w apply only to manual tangents")
                cur[side] = {"mode": mode}
        key["curve"] = cur or None
        if key["curve"] is None:
            key.pop("curve")
        # A unified write propagates the slope to the partner side —
        # _validate_staged_channel enforces the pair invariant.
        eff.update(action="set_tangent", key_id=key.get("id"),
                   before_curve=before_curve,
                   after_curve=copy.deepcopy(key.get("curve")),
                   affected_segments=_segs(),
                   resolved_tangents=_resolved())
        return _finish()

    _fail(f"unknown operation '{name}'")


def plan_ops(session: Session, tl: Timeline, ops: list) -> dict:
    """Stage a list of normalized-form ops against one timeline.

    Operations are evaluated in declared order against the staged
    result of the preceding operations. Returns the touched clips,
    their proposed states and the structured effects. Nothing here
    writes — the preview path discards ``states``; the commit path
    persists it via ``commit_ops``. Intra-batch references: channels
    and params targeted by earlier ops resolve normally (the staged
    channel exists); keyframes created earlier in the same batch carry
    no identity yet and so cannot be referenced — a deterministic
    boundary, not an ambiguous one.
    """
    from app.domain import timeline as tld
    if not isinstance(ops, list) or not ops:
        _fail("operations must be a non-empty list")
    if len(ops) > BATCH_MAX_OPS:
        _fail(f"at most {BATCH_MAX_OPS} operations per batch "
              f"(got {len(ops)})")
    tl_fps = Fraction(tl.fps_num, tl.fps_den)
    clips: dict[str, TimelineClip] = {}
    states: dict[str, dict] = {}
    effects: list[dict] = []
    for idx, raw in enumerate(ops):
        if isinstance(raw, dict) and raw.get("op") == "anim.preset_apply":
            # AVEP-2-I4 — normalization needs the preset library
            # (session) and the timeline (fps + project scope).
            from app.domain import anim_presets
            o = anim_presets.normalize_apply(session, tl, raw, idx)
        else:
            o = _normalize_op(raw, idx)
        clip = clips.get(o["clip_id"])
        if clip is None:
            clip = tld.get_clip(session, tl, o["clip_id"])
            clips[o["clip_id"]] = clip
            states[o["clip_id"]] = copy.deepcopy(
                clip_anim_state(session, clip.id))
        effects.append(_stage_op(states[o["clip_id"]], clip, tl_fps, o))
    return {"clips": clips, "states": states, "effects": effects}


def commit_ops(session: Session, tl: Timeline, ops: list, *,
               command_id: str | None, summary: str) -> list[dict]:
    """Validate, stage and persist a set of ops in the caller's
    transaction, then push ONE coherent timeline revision — identical
    semantics for an individual command and a batch element."""
    from app.domain import timeline as tld
    if tl.status != "active":
        _fail("timeline is archived")
    plan = plan_ops(session, tl, ops)
    for clip_id, state in plan["states"].items():
        set_clip_animation(session, plan["clips"][clip_id], state)
    tld._touch(session, tl, command_id=command_id, summary=summary)
    return plan["effects"]


def restore_clip_animation(session: Session, clip: TimelineClip,
                           anim: Any) -> None:
    """Revision-restore: reconcile the clip's channels to the
    snapshot's exact set (identity-preserving). ``None`` (a snapshot
    that predates animation) restores the empty state — reverting to
    an unanimated revision removes animation."""
    if anim is None:
        delete_clip_animation(session, clip.id)
        return
    norm = validate_state(anim)
    have = {r.id: r for r in list_clip_rows(session, clip.id)}
    want = {c["channel"].id: c for c in norm["channels"]}
    for rid, row in have.items():
        if rid not in want:
            session.delete(row)
    for cid, chd in want.items():
        keys_json = _channel_to_keys_json(chd["channel"])
        if cid in have:
            row = have[cid]
            row.time_domain = chd["channel"].time_domain
            row.enabled = chd["channel"].enabled
            row.static_value = chd["channel"].static_value
            row.origin_tl_frames = chd["origin_tl_frames"]
            row.keys_json = keys_json
        else:
            session.add(_channel_to_row(
                clip.project_id, clip.id, chd["channel"],
                chd["origin_tl_frames"]))
    session.flush()
