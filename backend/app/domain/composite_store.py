"""AVEP-4-I5 — durable compositing persistence + governed ops.

``composite_layers`` rows — ``composite/v1`` per-clip compositing
state (one row per clip). Rows are clip-scoped timeline state:
snapshots capture them, ``_restore_snapshot`` reconciles them
(undo/redo), and clip lifecycle hooks (split/duplicate/delete)
maintain them with exactly the ``spatial_bindings`` semantics.

The matte source is a clip identity on the SAME timeline — no FK:
unavailability (deleted/absent/uncommitted) is a declared evaluation
and admission state, not a referential violation. Self-reference,
cycles and cross-project sources are refused at validation and at
export/preview admission (``composite.admission_check``).

Governed editing mirrors spatial_store: ops are staged on an
in-memory copy of the persisted layer state, validated end-to-end,
then written once — the preview path runs the identical planner so a
preview shows the real refusal. A locked layer refuses property
mutations until unlocked (the lock op itself always runs).
"""
from __future__ import annotations

import copy
import json
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import (
    CompositeLayer, Timeline, TimelineClip, TimelineTrack, utcnow)
from app.domain import composite as COMP
from app.domain.timeline import TimelineError


class CompositeStoreError(TimelineError):
    """Persistence-boundary violation — same 422 surface as
    TimelineError/SpatialStoreError."""


def _fail(msg: str) -> None:
    raise CompositeStoreError(msg)


def _row_matte(row: CompositeLayer) -> dict:
    try:
        m = json.loads(row.matte_json or "{}")
    except (TypeError, ValueError) as exc:
        _fail(f"composite layer {row.id}: malformed matte_json ({exc})")
    if not isinstance(m, dict):
        _fail(f"composite layer {row.id}: matte_json must be an object")
    return m


# ── composite/v1 contract <-> row ────────────────────────────────────

def layer_contract(row: CompositeLayer) -> dict:
    """The composite/v1 persisted state (no row identity)."""
    state = {"version": COMP.SCHEMA_VERSION,
             "enabled": bool(row.enabled),
             "blend_mode": row.blend_mode,
             "locked": bool(row.locked),
             "matte": _row_matte(row)}
    try:
        return COMP.validate_layer_state(state)
    except COMP.CompositeError as exc:
        _fail(f"composite layer {row.id}: {exc}")


def layer_state(row: CompositeLayer) -> dict:
    """API/snapshot shape — the contract state plus row identity."""
    return {**layer_contract(row), "id": row.id,
            "clip_id": row.clip_id, "revision": row.revision}


def _layer_row(session: Session, clip_id: str) -> CompositeLayer | None:
    return session.execute(
        select(CompositeLayer).where(
            CompositeLayer.clip_id == clip_id)).scalar_one_or_none()


def clip_composite_state(session: Session, clip_id: str) -> dict:
    """Persisted composite state for one clip — ``{version, layer}``
    where layer is null when the clip carries none (inert)."""
    row = _layer_row(session, clip_id)
    return {"version": COMP.SCHEMA_VERSION,
            "layer": None if row is None else layer_state(row)}


def _write_layer(session: Session, clip: TimelineClip,
                 state: dict) -> CompositeLayer:
    """Update the clip's layer row from a validated contract state."""
    row = _layer_row(session, clip.id)
    if row is None:
        _fail(f"clip '{clip.id}' has no composite layer")
    st = COMP.validate_layer_state(state)
    row.enabled = st["enabled"]
    row.blend_mode = st["blend_mode"]
    row.locked = st["locked"]
    row.matte_json = json.dumps(st["matte"], sort_keys=True)
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    return row


def _validate_matte_op(session: Session, tl, clip_id: str,
                       matte: dict) -> None:
    """Reference resolution for a proposed matte: the source clip must
    exist on THIS timeline (cross-project/cross-timeline refused), be
    a visual element (video lane) and not be the layer itself."""
    if matte.get("mode") in (None, "none"):
        return
    from app.domain import timeline as tld
    sid = matte.get("source_clip_id")
    try:
        src = tld.get_clip(session, tl, str(sid or ""))
    except KeyError:
        _fail(f"matte source '{sid}' is not a clip on this timeline — "
              "cross-timeline/cross-project references are refused")
    if src.id == clip_id:
        _fail(f"clip '{clip_id}' cannot matte-reference itself")
    tr = session.get(TimelineTrack, src.track_id)
    if tr is not None and tr.kind == "audio":
        _fail(f"matte source '{sid}' is on an audio lane — matte "
              "sources must be visual elements")


def set_layer(session: Session, clip: TimelineClip,
              fields: dict) -> CompositeLayer:
    """Create-or-update the clip's layer row (timeline.composite.set).
    Fields are validated against the full contract before write."""
    state = dict(COMP.LAYER_DEFAULTS)
    state["matte"] = dict(COMP.MATTE_DEFAULTS)
    row = _layer_row(session, clip.id)
    if row is not None:
        if row.locked and fields.get("locked") is not False:
            _fail(f"clip '{clip.id}' layer is locked — unlock before "
                  "mutating composite properties")
        state = layer_contract(row)
    for k in ("enabled", "blend_mode", "locked"):
        if k in fields:
            state[k] = fields[k]
    try:
        st = COMP.validate_layer_state(state)
    except COMP.CompositeError as exc:
        _fail(str(exc))
    if row is None:
        row = CompositeLayer(
            project_id=clip.project_id, clip_id=clip.id,
            enabled=st["enabled"], blend_mode=st["blend_mode"],
            locked=st["locked"],
            matte_json=json.dumps(st["matte"], sort_keys=True))
        session.add(row)
        session.flush()
        return row
    return _write_layer(session, clip, st)


def set_matte(session: Session, clip: TimelineClip,
              matte: dict) -> CompositeLayer:
    """Bind/replace/clear the clip's track matte
    (timeline.composite.matte)."""
    row = _layer_row(session, clip.id)
    if row is None:
        _fail(f"clip '{clip.id}' has no composite layer — "
              "timeline.composite.set first")
    if row.locked:
        _fail(f"clip '{clip.id}' layer is locked — unlock before "
              "mutating composite properties")
    state = layer_contract(row)
    m = dict(COMP.MATTE_DEFAULTS)
    for k in ("mode", "source_clip_id"):
        if k in matte:
            m[k] = matte[k]
    if m["mode"] == "none":
        m["source_clip_id"] = None
    state["matte"] = m
    try:
        st = COMP.validate_layer_state(state)
    except COMP.CompositeError as exc:
        _fail(str(exc))
    from app.domain import timeline as tld
    tl = session.get(Timeline, clip.timeline_id)
    if st["matte"]["mode"] != "none":
        _validate_matte_op(session, tl, clip.id, st["matte"])
        # Cross-clip cycle: stage the reference then run the DAG
        # check over the whole timeline's committed edges.
        edges = _timeline_edges(session, tl.id, exclude_clip=clip.id)
        edges[clip.id] = st["matte"]["source_clip_id"]
        try:
            COMP.check_matte_graph(edges)
        except COMP.CompositeError as exc:
            _fail(str(exc))
    return _write_layer(session, clip, st)


def reset_layer(session: Session, clip: TimelineClip) -> bool:
    """timeline.composite.reset — the row is removed: the clip returns
    to the inert neutral state (no composite data)."""
    return bool(session.execute(
        delete(CompositeLayer).where(
            CompositeLayer.clip_id == clip.id)).rowcount)


def delete_clip_composite(session: Session, clip_id: str) -> None:
    session.execute(delete(CompositeLayer).where(
        CompositeLayer.clip_id == clip_id))


def _timeline_edges(session: Session, timeline_id: str,
                    exclude_clip: str | None = None) -> dict[str, str]:
    """Committed ACTIVE matte edges across the timeline — for cycle
    detection when a new edge is staged."""
    rows = session.execute(
        select(CompositeLayer).join(
            TimelineClip, CompositeLayer.clip_id == TimelineClip.id
        ).where(TimelineClip.timeline_id == timeline_id)
    ).scalars().all()
    edges: dict[str, str] = {}
    for r in rows:
        if r.clip_id == exclude_clip or not r.enabled:
            continue
        m = _row_matte(r)
        if m.get("mode") not in (None, "none") and m.get("source_clip_id"):
            edges[r.clip_id] = m["source_clip_id"]
    return edges


# ── lifecycle hooks (called from domain.timeline / commands) ────────

def on_split(session: Session, clip: TimelineClip, right: TimelineClip,
             **_) -> None:
    """Split continuity — both fragments keep the same composite
    state; the right fragment is a new row (new identity) with the
    same matte reference (it still targets the same source clip)."""
    row = _layer_row(session, clip.id)
    if row is None:
        return
    session.add(CompositeLayer(
        project_id=clip.project_id, clip_id=right.id,
        enabled=row.enabled, blend_mode=row.blend_mode,
        locked=row.locked, matte_json=row.matte_json))
    session.flush()


def copy_clip_composite(session: Session, project_id: str,
                        src_clip_id: str, dst_clip_id: str,
                        clip_idmap: dict[str, str] | None = None) -> None:
    """Identity-creating copy — new row id; the matte source remaps
    through ``clip_idmap`` on timeline/project duplication (a source
    outside the map resets the matte to none — copied rows never
    dangle)."""
    row = _layer_row(session, src_clip_id)
    if row is None:
        return
    matte = _row_matte(row)
    if clip_idmap is not None and matte.get("source_clip_id"):
        sid = clip_idmap.get(matte["source_clip_id"])
        if sid is None:
            matte = dict(COMP.MATTE_DEFAULTS)
        else:
            matte = dict(matte, source_clip_id=sid)
    session.add(CompositeLayer(
        project_id=project_id, clip_id=dst_clip_id,
        enabled=row.enabled, blend_mode=row.blend_mode,
        locked=row.locked,
        matte_json=json.dumps(matte, sort_keys=True)))
    session.flush()


def restore_clip_composite(session: Session, clip: TimelineClip,
                           snap: Any) -> None:
    """Revision-restore: reconcile the clip's layer to the snapshot's
    exact state (identity-preserving). None removes the row. The
    committed reference is restored verbatim — an unresolved source
    is a legitimate committed state (declared unavailable, admitted
    refusal), exactly like the delete-source lifecycle."""
    if snap is None:
        delete_clip_composite(session, clip.id)
        return
    snapd = {k: v for k, v in dict(snap).items()
             if k in COMP.LAYER_DEFAULTS}
    try:
        st = COMP.validate_layer_state(snapd)
    except COMP.CompositeError as exc:
        _fail(f"snapshot layer: {exc}")
    row = _layer_row(session, clip.id)
    fields = {"enabled": st["enabled"], "blend_mode": st["blend_mode"],
              "locked": st["locked"],
              "matte_json": json.dumps(st["matte"], sort_keys=True)}
    if row is None:
        session.add(CompositeLayer(
            project_id=clip.project_id, clip_id=clip.id, **fields))
    else:
        for k, v in fields.items():
            setattr(row, k, v)
        row.revision += 1
    session.flush()


# ── governed layer operations (UCC surface) ─────────────────────────
#
# Ops staged on a copy of the persisted layer state — the same
# preview→approval→commit semantics as spatial_store.plan_binding_ops.
COMPOSITE_OP_NAMES = (
    "composite.enable", "composite.blend", "composite.lock",
    "composite.matte", "composite.reset")

_COMPOSITE_OP_FIELDS: dict[str, frozenset] = {
    "composite.enable": frozenset({"op", "clip_id", "enabled"}),
    "composite.blend": frozenset({"op", "clip_id", "blend_mode"}),
    "composite.lock": frozenset({"op", "clip_id", "locked"}),
    "composite.matte": frozenset(
        {"op", "clip_id", "mode", "source_clip_id"}),
    "composite.reset": frozenset({"op", "clip_id"}),
}

BATCH_MAX_OPS = 32


def _normalize_op(raw: Any, idx: int) -> dict:
    """Envelope + field validation for one staged layer operation."""
    from app.domain import anim_store
    if not isinstance(raw, dict):
        _fail(f"operation {idx} must be an object")
    name = raw.get("op")
    if name not in COMPOSITE_OP_NAMES:
        _fail(f"operation {idx}: unknown composite operation '{name}'")
    extra = set(raw) - _COMPOSITE_OP_FIELDS[name]
    if extra:
        _fail(f"operation {idx}: unknown field(s) "
              + ", ".join(sorted(extra)))
    o: dict[str, Any] = {
        "op": name,
        "clip_id": anim_store._op_str(raw.get("clip_id"), "clip_id")}
    if name == "composite.enable":
        o["enabled"] = anim_store._op_bool(
            raw.get("enabled"), "enabled")
    elif name == "composite.blend":
        v = raw.get("blend_mode")
        if v not in COMP.BLEND_MODES:
            _fail("blend_mode must be one of "
                  + ", ".join(COMP.BLEND_MODES))
        o["blend_mode"] = v
    elif name == "composite.lock":
        o["locked"] = anim_store._op_bool(raw.get("locked"), "locked")
    elif name == "composite.matte":
        v = raw.get("mode")
        if v not in COMP.MATTE_MODES:
            _fail("mode must be one of " + ", ".join(COMP.MATTE_MODES))
        o["mode"] = v
        if v != "none":
            o["source_clip_id"] = anim_store._op_str(
                raw.get("source_clip_id"), "source_clip_id")
        elif raw.get("source_clip_id") is not None:
            o["source_clip_id"] = anim_store._op_str(
                raw["source_clip_id"], "source_clip_id")
    return o


def _stage_op(session: Session, tl, state: dict, clip: TimelineClip,
              o: dict, staged_edges: dict[str, str]) -> dict:
    """Apply one normalized op to the staged layer state; return the
    structured effect (mirrors spatial_store._stage_spatial_op)."""
    name = o["op"]
    eff: dict[str, Any] = {"op": name, "clip_id": clip.id}
    if state.get("locked") and name != "composite.lock":
        _fail(f"clip '{clip.id}' layer is locked — unlock before "
              "mutating composite properties")
    if name == "composite.enable":
        before = state["enabled"]
        state["enabled"] = o["enabled"]
        eff.update(action="enable", before=before, after=o["enabled"],
                   note=("composite state inert — the layer renders "
                         "through the byte-identical legacy path"
                         if not o["enabled"] else
                         "composite state active"))
        return eff
    if name == "composite.blend":
        before = state["blend_mode"]
        state["blend_mode"] = o["blend_mode"]
        eff.update(action="blend", before=before, after=o["blend_mode"])
        return eff
    if name == "composite.lock":
        before = state["locked"]
        state["locked"] = o["locked"]
        eff.update(action="lock", before=before, after=o["locked"],
                   note=("composite-property edits refuse while locked "
                         "— rendered output is unchanged"))
        return eff
    if name == "composite.reset":
        state.update(copy.deepcopy(COMP.LAYER_DEFAULTS))
        eff.update(action="reset", after=dict(state))
        return eff
    # composite.matte — bind/replace/clear with reference + DAG checks.
    m = dict(COMP.MATTE_DEFAULTS)
    m["mode"] = o["mode"]
    m["source_clip_id"] = o.get("source_clip_id")
    if m["mode"] == "none":
        m["source_clip_id"] = None
    before = dict(state["matte"])
    if m["mode"] != "none":
        _validate_matte_op(session, tl, clip.id, m)
        edges = dict(staged_edges)
        edges[clip.id] = m["source_clip_id"]
        try:
            COMP.check_matte_graph(edges)
        except COMP.CompositeError as exc:
            _fail(str(exc))
        staged_edges[clip.id] = m["source_clip_id"]
    else:
        staged_edges.pop(clip.id, None)
    state["matte"] = m
    eff.update(action="matte", before=before, after=dict(m))
    return eff


def plan_layer_ops(session: Session, tl: Timeline, clip_id: str,
                   ops: list) -> dict:
    """Stage normalized-form composite ops against one layered clip.
    Returns the proposed state + effects; nothing writes (the preview
    path discards ``state``; commit persists it)."""
    from app.domain import timeline as tld
    if not isinstance(ops, list) or not ops:
        _fail("operations must be a non-empty list")
    if len(ops) > BATCH_MAX_OPS:
        _fail(f"at most {BATCH_MAX_OPS} composite operations per "
              f"batch (got {len(ops)})")
    clip = tld.get_clip(session, tl, clip_id)
    row = _layer_row(session, clip.id)
    if row is None:
        _fail(f"clip '{clip_id}' has no composite layer — "
              "timeline.composite.set first")
    state = copy.deepcopy(layer_contract(row))
    edges = _timeline_edges(session, tl.id, exclude_clip=clip.id)
    effects = [_stage_op(session, tl, state, clip,
                         _normalize_op(raw, idx), edges)
               for idx, raw in enumerate(ops)]
    try:
        COMP.validate_layer_state(state)
    except COMP.CompositeError as exc:
        _fail(str(exc))
    return {"clip": clip, "state": state, "effects": effects}


def commit_layer_ops(session: Session, tl: Timeline, clip_id: str,
                     ops: list, *, command_id: str | None,
                     summary: str) -> list[dict]:
    """Validate, stage and persist layer ops in the caller's
    transaction, then push ONE coherent timeline revision."""
    from app.domain import timeline as tld
    if tl.status != "active":
        _fail("timeline is archived")
    plan = plan_layer_ops(session, tl, clip_id, ops)
    _write_layer(session, plan["clip"], plan["state"])
    tld._touch(session, tl, command_id=command_id, summary=summary)
    return plan["effects"]
