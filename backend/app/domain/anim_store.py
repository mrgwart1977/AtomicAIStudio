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

import json
from fractions import Fraction
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import AnimChannel, TimelineClip, new_id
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
