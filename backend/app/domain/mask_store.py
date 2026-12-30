"""AVEP-4-I2 — durable mask persistence and the governed ``mask.*``
op surface.

``mask_masks`` rows hold one ``maskshape/v1`` member each; the clip's
ordered stack is its rows by ``position`` (``maskstack/v1``). The
contract module (``app.domain.mask``) is the sole authority on
semantics — this module is row decode + contract validation +
revision/journal plumbing.

Write path: entity commands (``mask.*``) bump the mask's own
revision + ``entity_revisions`` trail — the same
preview→approval→commit semantics as every governed mutation.

Undo scope (declared): ``mask.update``, ``mask.ops`` and
``mask.reorder`` are undoable from the bounded before-snapshot in the
command audit. ``mask.create``/``duplicate``/``delete`` are not
undoable — creation is a fresh identity (UNDO-B extension, same
contract family as tracking).
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    EntityRevision,
    Mask,
    TimelineClip,
    TrackingTrack,
    new_id,
    utcnow,
)
from app.domain import mask as M
from app.domain.timeline import TimelineError

MAX_MASKS_PER_CLIP = M.MAX_MASKS_PER_CLIP
DOC_MAX_OPS = M.MAX_OPS


class MaskStoreError(TimelineError):
    """Persistence-boundary violation — same 422 surface as
    TimelineError/TrackStoreError."""


def _fail(msg: str) -> None:
    raise MaskStoreError(msg)


def _mask_row(session: Session, project_id: str, mask_id: str
              ) -> Mask:
    row = session.execute(
        select(Mask).where(Mask.id == mask_id,
                           Mask.project_id == project_id)
    ).scalar_one_or_none()
    if row is None:
        raise KeyError(mask_id)
    return row


def _clip_row(session: Session, project_id: str, clip_id: str
              ) -> TimelineClip:
    row = session.execute(
        select(TimelineClip).where(
            TimelineClip.id == clip_id,
            TimelineClip.project_id == project_id)
    ).scalar_one_or_none()
    if row is None:
        _fail(f"clip '{clip_id}' not found in this project")
    return row


def _spec_meta(row: Mask) -> dict:
    try:
        meta = json.loads(row.spec_json or "{}")
    except (TypeError, ValueError):
        meta = {}
    return meta if isinstance(meta, dict) else {}


def _spec_text(doc: dict) -> str:
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    if len(text.encode("utf-8")) > M.MASK_DOC_MAX_BYTES:
        _fail(f"mask spec exceeds {M.MASK_DOC_MAX_BYTES} bytes")
    return text


def mask_doc(row: Mask) -> dict:
    """The persisted maskshape/v1 member document."""
    doc = _spec_meta(row)
    doc["id"] = row.id
    doc["enabled"] = bool(row.enabled)
    return doc


def mask_state(session: Session, row: Mask) -> dict:
    return {"id": row.id, "clip_id": row.clip_id,
            "position": row.position, "name": row.name,
            "enabled": bool(row.enabled),
            "doc": mask_doc(row), "revision": row.revision,
            "created_at": str(row.created_at),
            "updated_at": str(row.updated_at)}


def stack_rows(session: Session, clip_id: str) -> list[Mask]:
    return list(session.execute(
        select(Mask).where(Mask.clip_id == clip_id)
        .order_by(Mask.position, Mask.id)).scalars().all())


def clip_mask_state(session: Session, clip_id: str) -> dict | None:
    """The clip's maskstack/v1 document for the EDL — None when the
    clip owns no rows at all (legacy neutral)."""
    rows = stack_rows(session, clip_id)
    if not rows:
        return None
    return {"contract": M.STACK_CONTRACT,
            "masks": [mask_doc(r) for r in rows]}


def _write_mask_revision(session: Session, row: Mask, *,
                         command_id: str | None = None,
                         summary: str = "") -> None:
    session.add(EntityRevision(
        entity_type="mask_mask", entity_id=row.id,
        project_id=row.project_id, revision=row.revision,
        snapshot_json={"id": row.id, "clip_id": row.clip_id,
                       "position": row.position,
                       "name": row.name,
                       "enabled": bool(row.enabled),
                       "spec": _spec_meta(row),
                       "revision": row.revision},
        summary=summary, command_id=command_id))


def _next_position(session: Session, clip_id: str) -> int:
    rows = stack_rows(session, clip_id)
    return (rows[-1].position + 1) if rows else 0


def _validate_track_ref(session: Session, project_id: str,
                        binding: dict, clip: TimelineClip
                        ) -> dict:
    """Resolve a binding's track reference: same project, video-source
    alignment (the track's pinned source must be the clip's source),
    optional revision pin. Returns the normalized binding."""
    if not binding.get("enabled") or not binding.get("track_id"):
        return binding
    tid = binding["track_id"]
    row = session.execute(
        select(TrackingTrack).where(
            TrackingTrack.id == tid,
            TrackingTrack.project_id == project_id)
    ).scalar_one_or_none()
    if row is None:
        _fail(f"binding track '{tid}' not found in this project")
    meta = _track_meta(row)
    src = (meta.get("source") or {})
    # A binding is only meaningful when the tracked source IS the
    # clip's pinned source — masks evaluate in source pixels.
    if src.get("asset_id") and src["asset_id"] != clip.source_asset_id:
        _fail("binding track's source asset does not match the "
              "clip's pinned source")
    if binding.get("mode") == "region" and row.kind != "rect":
        _fail("region-mode binding requires a rect track")
    if binding.get("track_revision") and \
            binding["track_revision"] != row.revision:
        _fail("track revision conflict: expected "
              f"{binding['track_revision']}, current {row.revision}")
    binding["track_revision"] = row.revision
    return binding


def _track_meta(row: TrackingTrack) -> dict:
    try:
        meta = json.loads(row.spec_json or "{}")
    except (TypeError, ValueError):
        meta = {}
    return meta if isinstance(meta, dict) else {}


def track_docs_for_stack(session: Session, stack: dict
                         ) -> dict[str, dict]:
    """Resolved ``atomic-track/v1`` docs for every ENABLED binding in
    a stack — the pinned geometry an export immortalizes."""
    from app.domain import tracking_store as ts
    out: dict[str, dict] = {}
    for m in (stack or {}).get("masks") or []:
        b = m.get("binding") or {}
        if not b.get("enabled") or not b.get("track_id"):
            continue
        row = session.execute(
            select(TrackingTrack).where(
                TrackingTrack.id == b["track_id"])
        ).scalar_one_or_none()
        if row is None:
            continue   # binding stays a declared reference — eval
            # reports it unavailable rather than failing here
        out[row.id] = ts.track_doc(session, row)
    return out


def _build_doc(mask_id: str, payload_doc: dict,
               base: dict | None = None) -> dict:
    doc = dict(base or {})
    doc.update(payload_doc)
    doc["id"] = mask_id
    doc["contract"] = M.MASK_CONTRACT
    try:
        return M.validate_mask_doc(doc)
    except M.MaskError as exc:
        _fail(str(exc))
    raise AssertionError


# ── lifecycle ───────────────────────────────────────────────────────

def create_mask(session: Session, project_id: str, *, clip_id: str,
                shape: dict, name: str = "", position: int | None = None,
                enabled: bool = True, opacity: Any = None,
                feather: Any = None, expansion: Any = None,
                inverted: Any = None, op: Any = None,
                animation: Any = None, binding: Any = None,
                command_id: str | None = None,
                summary: str = "") -> Mask:
    clip = _clip_row(session, project_id, clip_id)
    rows = stack_rows(session, clip_id)
    if len(rows) >= MAX_MASKS_PER_CLIP:
        _fail(f"at most {MAX_MASKS_PER_CLIP} masks per clip")
    if not isinstance(enabled, bool):
        _fail("enabled must be a boolean")
    if position is None:
        position = _next_position(session, clip_id)
    position = int(position)
    if position < 0:
        _fail("position must be ≥ 0")
    mid = new_id()
    doc = {"shape": shape, "name": name or ""}
    if opacity is not None:
        doc["opacity"] = opacity
    if feather is not None:
        doc["feather"] = feather
    if expansion is not None:
        doc["expansion"] = expansion
    if inverted is not None:
        doc["inverted"] = inverted
    if op is not None:
        doc["op"] = op
    if animation is not None:
        doc["animation"] = animation
    if binding is not None:
        doc["binding"] = binding
    doc = _build_doc(mid, doc)
    doc["binding"] = _validate_track_ref(
        session, project_id, doc["binding"], clip)
    row = Mask(id=mid, project_id=project_id, clip_id=clip_id,
               position=position, name=doc["name"],
               enabled=enabled, spec_json=_spec_text(doc))
    session.add(row)
    session.flush()
    _write_mask_revision(session, row, command_id=command_id,
                         summary=summary or "Created mask")
    return row


def update_mask(session: Session, row: Mask, *,
                name: str | None = None,
                enabled: bool | None = None,
                shape: Any = None, opacity: Any = None,
                feather: Any = None, expansion: Any = None,
                inverted: Any = None, op: Any = None,
                animation: Any = None, binding: Any = None,
                command_id: str | None = None,
                summary: str = "") -> Mask:
    doc = _spec_meta(row)
    fields = {"shape": shape, "opacity": opacity,
              "feather": feather, "expansion": expansion,
              "inverted": inverted, "op": op,
              "animation": animation, "binding": binding}
    changed = {k: v for k, v in fields.items() if v is not None}
    clip = _clip_row(session, row.project_id, row.clip_id)
    if name is not None:
        changed["name"] = str(name)[:120]
    doc = _build_doc(row.id, changed, base=doc)
    doc["binding"] = _validate_track_ref(
        session, row.project_id, doc["binding"], clip)
    if name is not None:
        row.name = doc["name"]
    if enabled is not None:
        if not isinstance(enabled, bool):
            _fail("enabled must be a boolean")
        row.enabled = enabled
    row.spec_json = _spec_text(doc)
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_mask_revision(session, row, command_id=command_id,
                         summary=summary or "Updated mask")
    return row


def delete_mask(session: Session, row: Mask) -> None:
    session.delete(row)
    session.flush()


def duplicate_mask(session: Session, row: Mask, *,
                   name: str | None = None,
                   command_id: str | None = None) -> Mask:
    rows = stack_rows(session, row.clip_id)
    if len(rows) >= MAX_MASKS_PER_CLIP:
        _fail(f"at most {MAX_MASKS_PER_CLIP} masks per clip")
    doc = dict(_spec_meta(row))
    doc["name"] = name if name is not None else doc.get("name", "")
    nid = new_id()
    doc["id"] = nid
    dup = Mask(id=nid, project_id=row.project_id,
               clip_id=row.clip_id,
               position=_next_position(session, row.clip_id),
               name=doc["name"], enabled=bool(row.enabled),
               spec_json=_spec_text(doc))
    session.add(dup)
    session.flush()
    _write_mask_revision(session, dup, command_id=command_id,
                         summary="Duplicated mask")
    return dup


def reorder_stack(session: Session, project_id: str, clip_id: str,
                  mask_ids: list[str]) -> list[Mask]:
    rows = stack_rows(session, clip_id)
    have = {r.id: r for r in rows}
    if sorted(mask_ids) != sorted(have) or len(mask_ids) != len(rows):
        _fail("mask_ids must be exactly the clip's current stack "
              "membership")
    for i, mid in enumerate(mask_ids):
        r = have[mid]
        if r.position != i:
            r.position = i
            r.revision += 1
            r.updated_at = utcnow()
            session.flush()
            _write_mask_revision(
                session, r, summary="Reordered stack")
    return stack_rows(session, clip_id)


# ── mask.ops — the bounded atomic batch ─────────────────────────────

_OPS_SCHEMA = {
    "geometry.set": {"shape"},
    "key.add": {"channel", "frame", "id"},
    "key.update": {"channel", "key_id"},
    "key.move": {"channel", "key_id", "to_frame"},
    "key.delete": {"channel", "key_id"},
    "props.set": set(),          # any of the property fields
    "bind": {"track_id"},
    "unbind": set(),
    "binding.update": set(),
    "correct": {"frame", "shape"},
    "enable": {"value"},
}
# inside an ops entry "op" is the operation name — the combine
# operation is addressed as "combine" and maps onto doc["op"]
_PROP_FIELDS = ("opacity", "feather", "expansion", "inverted",
                "combine", "name")
_BIND_FIELDS = ("ref_frame", "ref_pos", "ref_rect", "offset", "mode",
                "confidence_min", "lost_policy")


def _op_str(v: Any, name: str) -> str:
    if not isinstance(v, str) or not v:
        _fail(f"{name} must be a non-empty string")
    return v


def _validate_ops(operations: Any) -> list[dict]:
    if not isinstance(operations, list) \
            or not 1 <= len(operations) <= DOC_MAX_OPS:
        _fail(f"operations must be a list of 1..{DOC_MAX_OPS} entries")
    out = []
    for i, raw in enumerate(operations):
        if not isinstance(raw, dict):
            _fail(f"operations[{i}] must be an object")
        op = _op_str(raw.get("op"), f"operations[{i}].op")
        if op not in _OPS_SCHEMA:
            _fail(f"operations[{i}].op '{op}' is not a supported "
                  "mask op")
        required = _OPS_SCHEMA[op]
        missing = required - set(raw)
        if missing:
            _fail(f"operations[{i}] missing field(s): "
                  + ", ".join(sorted(missing)))
        o = {"op": op}
        for k, v in raw.items():
            if k != "op":
                o[k] = v
        out.append(o)
    return out


def _apply_op(session: Session, row: Mask, doc: dict, o: dict,
              clip: TimelineClip, effects: list) -> None:
    """One staged op on the working doc — validation surfaces the
    same refusal the commit path would."""
    op = o["op"]
    anim = doc.setdefault("animation", {})
    if op == "geometry.set":
        doc["shape"] = M.canonicalize_shape(o.get("shape"))
        effects.append({"op": op, "kind": doc["shape"]["kind"]})
    elif op == "key.add":
        ch = _op_str(o.get("channel"), "key.add.channel")
        if ch not in ("geometry", "opacity", "feather", "expansion"):
            _fail("key.add.channel must be geometry|opacity|feather|"
                  "expansion")
        raw = {"id": o.get("id") or new_id(),
               "frame": o.get("frame"),
               "interp": o.get("interp", "hold")}
        if o.get("easing"):
            raw["easing"] = o["easing"]
        if o.get("origin"):
            raw["origin"] = o["origin"]
        if ch == "geometry":
            raw["shape"] = o.get("shape")
        else:
            raw["value"] = o.get("value")
        try:
            key = M.validate_key(raw, ch, doc["shape"]["kind"])
        except M.MaskError as exc:
            _fail(str(exc))
        keys = anim.setdefault(ch, [])
        if len(keys) >= M.MAX_KEYS:
            _fail(f"at most {M.MAX_KEYS} keys per channel")
        keys.append(key)
        keys.sort(key=lambda k: (k["frame"], k["id"]))
        effects.append({"op": op, "channel": ch, "frame": key["frame"],
                        "key_id": key["id"]})
    elif op == "key.update":
        ch = _op_str(o.get("channel"), "key.update.channel")
        keys = anim.get(ch) or []
        hit = [k for k in keys if k["id"] == o.get("key_id")]
        if not hit:
            _fail(f"key '{o.get('key_id')}' not in channel {ch}")
        k = hit[0]
        raw = dict(k)
        if o.get("interp") is not None:
            raw["interp"] = o["interp"]
        if "easing" in o:
            raw["easing"] = o["easing"]
        if ch == "geometry" and o.get("shape") is not None:
            raw["shape"] = o["shape"]
        elif ch != "geometry" and o.get("value") is not None:
            raw["value"] = o["value"]
        try:
            nk = M.validate_key(raw, ch, doc["shape"]["kind"])
        except M.MaskError as exc:
            _fail(str(exc))
        keys[keys.index(k)] = nk
        effects.append({"op": op, "channel": ch, "key_id": nk["id"]})
    elif op == "key.move":
        ch = _op_str(o.get("channel"), "key.move.channel")
        keys = anim.get(ch) or []
        hit = [k for k in keys if k["id"] == o.get("key_id")]
        if not hit:
            _fail(f"key '{o.get('key_id')}' not in channel {ch}")
        k = hit[0]
        nf = o.get("to_frame")
        if not isinstance(nf, int) or isinstance(nf, bool) \
                or nf < 0 or nf > 86_400:
            _fail("key.move.to_frame must be a source frame index")
        k["frame"] = nf
        keys.sort(key=lambda x: (x["frame"], x["id"]))
        effects.append({"op": op, "channel": ch,
                        "key_id": k["id"], "frame": nf})
    elif op == "key.delete":
        ch = _op_str(o.get("channel"), "key.delete.channel")
        keys = anim.get(ch) or []
        before = len(keys)
        anim[ch] = [k for k in keys if k["id"] != o.get("key_id")]
        if len(anim[ch]) == before:
            _fail(f"key '{o.get('key_id')}' not in channel {ch}")
        effects.append({"op": op, "channel": ch,
                        "key_id": o.get("key_id")})
    elif op == "props.set":
        touched = [f for f in _PROP_FIELDS if f in o]
        if not touched:
            _fail("props.set carries no property fields")
        for f in touched:
            if f == "name":
                continue
            doc["op" if f == "combine" else f] = o[f]
        effects.append({"op": op, "fields": touched})
    elif op == "bind":
        b = dict(doc.get("binding") or {})
        b["enabled"] = True
        b["track_id"] = _op_str(o.get("track_id"), "bind.track_id")
        for f in _BIND_FIELDS:
            if f in o:
                b[f] = o[f]
        if o.get("expected_track_revision") is not None:
            b["track_revision"] = int(o["expected_track_revision"])
        try:
            b = M.validate_binding(b)
        except M.MaskError as exc:
            _fail(str(exc))
        b = _validate_track_ref(session, row.project_id, b, clip)
        if b["ref_pos"] == [0.0, 0.0] and not o.get("ref_pos"):
            # default ref = the track's resolved position at ref_frame
            b = _default_ref(session, row, b)
        doc["binding"] = b
        effects.append({"op": op, "track_id": b["track_id"]})
    elif op == "unbind":
        b = dict(doc.get("binding") or {})
        b["enabled"] = False
        doc["binding"] = b
        effects.append({"op": op})
    elif op == "binding.update":
        b = dict(doc.get("binding") or {})
        for f in _BIND_FIELDS + ("track_id",):
            if f in o:
                b[f] = o[f]
        try:
            doc["binding"] = M.validate_binding(b)
        except M.MaskError as exc:
            _fail(str(exc))
        if doc["binding"].get("enabled"):
            doc["binding"] = _validate_track_ref(
                session, row.project_id, doc["binding"], clip)
        effects.append({"op": op})
    elif op == "correct":
        # manual frame correction — an authored geometry keyframe at
        # the corrected source frame; tracking rows are never touched.
        raw = {"id": o.get("id") or new_id(),
               "frame": o.get("frame"), "interp": "hold",
               "origin": "manual", "shape": o.get("shape")}
        try:
            key = M.validate_key(raw, "geometry", doc["shape"]["kind"])
        except M.MaskError as exc:
            _fail(str(exc))
        keys = anim.setdefault("geometry", [])
        if len(keys) >= M.MAX_KEYS:
            _fail(f"at most {M.MAX_KEYS} keys per channel")
        keys[:] = [k for k in keys if k["frame"] != key["frame"]]
        keys.append(key)
        keys.sort(key=lambda k: (k["frame"], k["id"]))
        effects.append({"op": op, "frame": key["frame"],
                        "key_id": key["id"]})
    elif op == "enable":
        val = o.get("value")
        if not isinstance(val, bool):
            _fail("enable.value must be a boolean")
        row.enabled = val
        effects.append({"op": op, "value": val})


def _default_ref(session: Session, row: Mask, b: dict) -> dict:
    """Bind-time convenience: ref_pos/ref_rect default from the
    track's resolved observation at ref_frame."""
    from app.domain import tracking_store as ts
    trow = session.execute(
        select(TrackingTrack).where(
            TrackingTrack.id == b["track_id"])).scalar_one_or_none()
    if trow is None:
        return b
    doc = ts.track_doc(session, trow)
    from app.domain import tracking as T
    o = T.eval_observation(doc, int(b["ref_frame"]))
    if "point" in o:
        b["ref_pos"] = list(o["point"])
    elif "rect" in o:
        r = o["rect"]
        b["ref_pos"] = [r[0] + r[2] / 2.0, r[1] + r[3] / 2.0]
        b["ref_rect"] = list(r)
    else:
        _fail(f"track has no position at ref_frame "
              f"{b['ref_frame']} — supply ref_pos explicitly")
    if b.get("mode") == "region" and not b.get("ref_rect") \
            and "rect" in o:
        b["ref_rect"] = list(o["rect"])
    return b


def plan_mask_ops(session: Session, row: Mask, operations: Any
                  ) -> dict:
    """Validate + stage effects against the working doc — the same
    logic commit replays (preview honesty)."""
    ops = _validate_ops(operations)
    clip = _clip_row(session, row.project_id, row.clip_id)
    doc = dict(_spec_meta(row))
    effects: list[dict] = []
    staged = Mask(id=row.id, project_id=row.project_id,
                  clip_id=row.clip_id, position=row.position,
                  name=row.name, enabled=bool(row.enabled),
                  spec_json=row.spec_json)
    for o in ops:
        _apply_op(session, staged, doc, o, clip, effects)
    doc["_kind"] = doc.get("shape", {}).get("kind")
    doc["id"] = row.id
    doc["contract"] = M.MASK_CONTRACT
    if doc.get("animation") is not None:
        doc["animation"] = dict(doc["animation"])
        doc["animation"]["_kind"] = doc["_kind"]
    try:
        M.validate_mask_doc(doc)
    except M.MaskError as exc:
        _fail(str(exc))
    return {"effects": effects, "doc": doc, "enabled": staged.enabled}


def commit_mask_ops(session: Session, row: Mask, operations: Any,
                    *, command_id: str | None = None,
                    summary: str = "") -> tuple[list[dict], dict]:
    plan = plan_mask_ops(session, row, operations)
    clip = _clip_row(session, row.project_id, row.clip_id)
    doc = dict(_spec_meta(row))
    enabled = bool(row.enabled)
    staged = Mask(id=row.id, project_id=row.project_id,
                  clip_id=row.clip_id, position=row.position,
                  name=row.name, enabled=enabled,
                  spec_json=row.spec_json)
    for o in _validate_ops(operations):
        _apply_op(session, staged, doc, o, clip, [])
    doc["id"] = row.id
    doc["contract"] = M.MASK_CONTRACT
    if doc.get("animation") is not None:
        doc["animation"] = dict(doc["animation"])
        doc["animation"]["_kind"] = doc.get("shape", {}).get("kind")
    try:
        doc = M.validate_mask_doc(doc)
    except M.MaskError as exc:
        _fail(str(exc))
    doc.pop("_kind", None)
    if doc.get("animation") is not None:
        doc["animation"].pop("_kind", None)
    if staged.enabled != enabled:
        row.enabled = staged.enabled
    row.spec_json = _spec_text(doc)
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_mask_revision(session, row, command_id=command_id,
                         summary=summary or "Applied mask ops")
    return plan["effects"], {"id": row.id, "revision": row.revision}


def restore_mask_doc(session: Session, row: Mask, before: dict
                     ) -> None:
    """Undo restore — the bounded before-snapshot lands exactly.
    ``enabled``/``id`` are row fields, never doc members."""
    doc = {k: v for k, v in (before.get("doc") or {}).items()
           if k not in ("enabled", "id", "_kind")}
    doc["id"] = row.id
    row.spec_json = _spec_text(doc)
    if "name" in before:
        row.name = before["name"]
    if "enabled" in before:
        row.enabled = bool(before["enabled"])
    if "position" in before:
        row.position = int(before["position"])
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()


def copy_project_masks(session: Session, src_project_id: str,
                       dst_project_id: str,
                       clip_idmap: dict[str, str],
                       track_idmap: dict[str, str]) -> None:
    """Project duplication — masks copy under their remapped clips;
    ``binding.track_id`` remaps through the cloned tracks (unmapped
    refs carry over — deterministic, never dropped)."""
    for r in session.execute(
            select(Mask).where(Mask.project_id == src_project_id)
    ).scalars().all():
        new_clip = clip_idmap.get(r.clip_id)
        if new_clip is None:
            continue
        meta = _spec_meta(r)
        bind = meta.get("binding") or {}
        if bind.get("track_id"):
            bind["track_id"] = track_idmap.get(
                bind["track_id"], bind["track_id"])
            meta["binding"] = bind
        session.add(Mask(
            id=new_id(), project_id=dst_project_id,
            clip_id=new_clip, position=r.position, name=r.name,
            enabled=r.enabled, spec_json=_spec_text(meta),
            revision=r.revision))
    session.flush()
