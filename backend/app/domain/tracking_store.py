"""AVEP-4-I1 — durable tracking persistence and the governed
``track.*`` op surface.

``tracking_tracks`` rows hold the ``atomic-track/v1`` identity +
method/source/anchor contract metadata (``spec_json``); per-frame
state lives in ``tracking_observations`` rows (CASCADE). Rebuilding a
track document is row-decode + contract validation — the contract
module (``app.domain.tracking``) is the sole authority on semantics.

Write path: entity commands (``track.*``) bump the track's own
revision + ``entity_revisions`` trail — the same
preview→approval→commit semantics as every governed mutation.
Automatic measurements never write directly: a tracking run produces
a proposal document on its job row; only ``track.results.apply``
turns a fresh, hash-pinned, non-stale proposal into committed rows.

Undo scope (declared): ``track.update``, ``track.ops`` and
``track.results.apply`` are undoable from bounded before-snapshots of
the affected observation rows. ``track.create``/``duplicate``/
``delete``/``run``/``retrack`` are not undoable — creation is a
fresh identity and accepted compute cannot be unspent.
"""
from __future__ import annotations

import copy
import hashlib
import json
from fractions import Fraction
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import (
    Asset,
    AssetVersion,
    EntityRevision,
    GenerationJob,
    TimelineClip,
    TrackingObservation,
    TrackingTrack,
    new_id,
    utcnow,
)
from app.domain import anim_store
from app.domain import tracking as T
from app.domain.timeline import TimelineError

PERSIST_VERSION = 1

MAX_TRACKS_PER_PROJECT = T.MAX_TRACKS_PER_PROJECT
DOC_MAX_OPS = T.DOC_MAX_OPS
SPEC_MAX_BYTES = T.MAX_DOC_BYTES


class TrackStoreError(TimelineError):
    """Persistence-boundary violation — same 422 surface as
    TimelineError/FollowStoreError."""


def _fail(msg: str) -> None:
    raise TrackStoreError(msg)


def _op_str(v: Any, name: str) -> str:
    return anim_store._op_str(v, name)


def _op_int(v: Any, name: str, lo: int, hi: int) -> int:
    return anim_store._op_int(v, name, lo, hi)


def _op_bool(v: Any, name: str) -> bool:
    return anim_store._op_bool(v, name)


def _finite(v: Any) -> float:
    return anim_store._finite(v)


# ── rows ↔ contract ─────────────────────────────────────────────────

def _track_row(session: Session, project_id: str, track_id: str
               ) -> TrackingTrack:
    row = session.execute(
        select(TrackingTrack).where(
            TrackingTrack.id == (track_id or ""),
            TrackingTrack.project_id == project_id)
    ).scalar_one_or_none()
    if row is None:
        raise KeyError(f"track '{track_id}' not found")
    return row


def _obs_rows(session: Session, track_id: str) -> list[TrackingObservation]:
    return list(session.execute(
        select(TrackingObservation).where(
            TrackingObservation.track_id == track_id)
        .order_by(TrackingObservation.frame,
                  TrackingObservation.kind)).scalars().all())


def _obs_row_dict(r: TrackingObservation) -> dict:
    geom = json.loads(r.geom_json or "{}")
    prov = json.loads(r.provenance_json or "{}")
    return {"frame": r.frame, "kind": r.kind,
            "visible": bool(r.visible), "confidence": r.confidence,
            "provenance": prov, "correction_id": r.correction_id,
            **geom}


def _spec_meta(row: TrackingTrack) -> dict:
    try:
        raw = json.loads(row.spec_json or "{}")
    except (TypeError, ValueError) as exc:
        _fail(f"track {row.id}: malformed spec_json ({exc})")
    if not isinstance(raw, dict):
        _fail(f"track {row.id}: spec_json is not an object")
    return raw


def track_doc(session: Session, row: TrackingTrack) -> dict:
    """The validated contract document: persisted metadata + every
    stored observation row, checked as one unit."""
    meta = _spec_meta(row)
    doc = {
        "schema": T.CONTRACT,
        "track_id": row.id,
        "kind": row.kind,
        "name": row.name,
        "enabled": bool(row.enabled),
        "method": meta.get("method"),
        "source": meta.get("source"),
        "clip_id": row.clip_id,
        "timeline_id": row.timeline_id,
        "anchor": meta.get("anchor"),
        "observations": [_obs_row_dict(r) for r in _obs_rows(session, row.id)],
        "revision": row.revision,
        "extension": meta.get("extension") or {},
    }
    try:
        return T.validate_track_doc(doc)
    except T.TrackError as exc:
        _fail(f"track {row.id}: {exc}")
    raise AssertionError


def track_state(session: Session, row: TrackingTrack) -> dict:
    doc = track_doc(session, row)
    return {"id": row.id, "contract": row.contract,
            "kind": row.kind, "name": row.name,
            "enabled": bool(row.enabled),
            "timeline_id": row.timeline_id, "clip_id": row.clip_id,
            "source_asset_id": row.source_asset_id,
            "doc": doc, "revision": row.revision,
            "created_at": str(row.created_at),
            "updated_at": str(row.updated_at)}


def list_tracks(session: Session, project_id: str) -> list[dict]:
    rows = session.execute(
        select(TrackingTrack).where(
            TrackingTrack.project_id == project_id)
        .order_by(TrackingTrack.id)).scalars().all()
    return [track_state(session, r) for r in rows]


def _spec_text(meta: dict) -> str:
    text = json.dumps(meta, sort_keys=True, separators=(",", ":"))
    if len(text.encode("utf-8")) > SPEC_MAX_BYTES:
        _fail(f"track spec exceeds {SPEC_MAX_BYTES} bytes")
    return text


def _write_track_revision(session: Session, row: TrackingTrack, *,
                          command_id: str | None = None,
                          summary: str = "") -> None:
    session.add(EntityRevision(
        entity_type="tracking_track", entity_id=row.id,
        project_id=row.project_id, revision=row.revision,
        snapshot_json={"id": row.id, "kind": row.kind,
                       "name": row.name, "enabled": bool(row.enabled),
                       "spec": _spec_meta(row),
                       "revision": row.revision},
        summary=summary, command_id=command_id))


# ── source resolution ───────────────────────────────────────────────

def _resolve_source(session: Session, project_id: str,
                    source_asset_id: str, clip_id: str | None,
                    timeline_id: str | None) -> tuple[Asset, dict, str | None, str | None]:
    """Pin the authoritative source descriptor for a track: the clip's
    pinned geometry when a clip is bound (its captured source identity
    never drifts with later versions), else the asset's current
    version probe. Refuses non-video/missing/VFR sources — tracking
    frame identity needs constant-rate frame geometry."""
    asset = session.get(Asset, source_asset_id or "")
    if asset is None or asset.project_id != project_id:
        _fail(f"source asset '{source_asset_id}' not found in this "
              "project")
    if asset.kind != "video":
        _fail(f"track sources must be video assets (asset "
              f"'{asset.name or asset.id}' is {asset.kind})")
    clip = None
    if clip_id:
        clip = session.execute(
            select(TimelineClip).where(
                TimelineClip.id == clip_id,
                TimelineClip.project_id == project_id)
        ).scalar_one_or_none()
        if clip is None:
            _fail(f"clip '{clip_id}' not found in this project")
        if clip.source_asset_id != asset.id:
            _fail(f"clip '{clip_id}' does not reference asset "
                  f"'{asset.id}' — a track binds one source")
    if clip is not None:
        if timeline_id and timeline_id != clip.timeline_id:
            _fail("timeline_id disagrees with the clip's timeline")
        timeline_id = clip.timeline_id
        sha = clip.source_sha256
        fps = Fraction(int(clip.src_fps_num), int(clip.src_fps_den))
        frames = int(clip.src_frames)
        ver = session.get(AssetVersion, clip.source_version_id)
        probe = ((ver.media_json or {}).get("probe") or {}) \
            if ver is not None else {}
        w = int(probe.get("width") or 0)
        h = int(probe.get("height") or 0)
    else:
        ver = session.get(AssetVersion, asset.current_version_id) \
            if asset.current_version_id else None
        probe = ((ver.media_json or {}).get("probe") or {}) \
            if ver is not None else {}
        sha = asset.sha256 or ""
        w = int(probe.get("width") or 0)
        h = int(probe.get("height") or 0)
        fps_v = probe.get("fps") or 0.0
        fps = Fraction(str(fps_v)).limit_denominator(100_000) \
            if fps_v else Fraction(0)
        frames = int(probe.get("frames") or 0)
        if probe.get("vfr"):
            _fail("variable-frame-rate sources are not trackable — "
                  "frame identity needs a constant-rate stream")
    if w <= 0 or h <= 0 or frames <= 0 or fps <= 0:
        _fail(f"source '{asset.name or asset.id}' has no probed frame "
              "geometry — tracking needs width/height/frames/fps")
    source = {"asset_id": asset.id, "sha256": sha or None,
              "width": w, "height": h, "frames": frames,
              "fps_num": fps.numerator, "fps_den": fps.denominator}
    try:
        source = T.validate_source(source)
    except T.TrackError as exc:
        _fail(str(exc))
    return asset, source, clip_id if clip else None, timeline_id


# ── lifecycle ───────────────────────────────────────────────────────

def create_track(session: Session, project_id: str, *, kind: str,
                 source_asset_id: str, anchor: dict,
                 clip_id: str | None = None,
                 timeline_id: str | None = None,
                 method: Any = None, name: str = "",
                 enabled: bool = False,
                 command_id: str | None = None,
                 summary: str = "") -> TrackingTrack:
    """Create a tracked target on a pinned source — created DISABLED
    (the enabled master switch is a separate governed op, the
    camera-follow convention). The anchor is the identity
    initialization: it also lands as the first ``corrected``
    observation — user-authored truth, never a measurement."""
    if kind not in T.TRACK_KINDS:
        _fail("kind must be one of " + ", ".join(T.TRACK_KINDS))
    if not isinstance(enabled, bool):
        _fail("enabled must be a boolean")
    asset, source, clip_id, timeline_id = _resolve_source(
        session, project_id, source_asset_id, clip_id, timeline_id)
    try:
        m = T.validate_method(method)
    except T.TrackError as exc:
        _fail(str(exc))
    if not isinstance(anchor, dict) or anchor.get("frame") is None:
        _fail("anchor must be {frame, point|rect} — the tracking "
              "identity needs an explicit initialization frame")
    try:
        af = T._int(anchor.get("frame"), "anchor.frame", 0,
                    source["frames"])
        ag = T.geometry_of(kind, anchor, source["width"],
                           source["height"])
        anchor_doc = {"frame": af, **ag}
    except T.TrackError as exc:
        _fail(str(exc))
    n = session.execute(
        select(TrackingTrack).where(
            TrackingTrack.project_id == project_id)).scalars().all()
    if len(n) >= MAX_TRACKS_PER_PROJECT:
        _fail(f"at most {MAX_TRACKS_PER_PROJECT} tracks per project")
    tid = new_id()
    meta = {"method": m, "source": source, "anchor": anchor_doc,
            "extension": {}}
    row = TrackingTrack(
        id=tid, project_id=project_id, kind=kind, name=name or "",
        timeline_id=timeline_id, clip_id=clip_id,
        source_asset_id=asset.id, contract=T.CONTRACT,
        enabled=enabled, spec_json=_spec_text(meta))
    session.add(row)
    session.flush()
    cid = new_id()
    session.add(TrackingObservation(
        project_id=project_id, track_id=tid, frame=af,
        kind="corrected", visible=True, confidence=None,
        geom_json=json.dumps(ag, sort_keys=True),
        provenance_json=json.dumps(
            {"src": "manual", "anchor": True}, sort_keys=True),
        correction_id=cid))
    session.flush()
    _write_track_revision(session, row, command_id=command_id,
                          summary=summary or "Created track")
    return row


def update_track(session: Session, row: TrackingTrack, *,
                 method: Any = None, name: str | None = None,
                 enabled: bool | None = None,
                 command_id: str | None = None,
                 summary: str = "") -> TrackingTrack:
    meta = _spec_meta(row)
    if method is not None:
        try:
            meta["method"] = T.validate_method(method)
        except T.TrackError as exc:
            _fail(str(exc))
        row.spec_json = _spec_text(meta)
    if name is not None:
        row.name = str(name)[:120]
    if enabled is not None:
        if not isinstance(enabled, bool):
            _fail("enabled must be a boolean")
        row.enabled = enabled
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_track_revision(session, row, command_id=command_id,
                          summary=summary or "Updated track")
    return row


def delete_track(session: Session, row: TrackingTrack) -> None:
    session.delete(row)   # observations CASCADE
    session.flush()


def duplicate_track(session: Session, row: TrackingTrack, *,
                    name: str | None = None,
                    command_id: str | None = None) -> TrackingTrack:
    n = session.execute(
        select(TrackingTrack).where(
            TrackingTrack.project_id == row.project_id)
    ).scalars().all()
    if len(n) >= MAX_TRACKS_PER_PROJECT:
        _fail(f"at most {MAX_TRACKS_PER_PROJECT} tracks per project")
    dup = TrackingTrack(
        project_id=row.project_id, kind=row.kind,
        name=name or (row.name + " copy").strip() or row.name,
        timeline_id=row.timeline_id, clip_id=row.clip_id,
        source_asset_id=row.source_asset_id, contract=row.contract,
        enabled=row.enabled, spec_json=row.spec_json)
    session.add(dup)
    session.flush()
    for o in _obs_rows(session, row.id):
        session.add(TrackingObservation(
            project_id=row.project_id, track_id=dup.id,
            frame=o.frame, kind=o.kind, visible=o.visible,
            confidence=o.confidence, geom_json=o.geom_json,
            provenance_json=o.provenance_json,
            correction_id=new_id() if o.correction_id else None))
    session.flush()
    _write_track_revision(session, dup, command_id=command_id,
                          summary="Duplicated track")
    return dup


def copy_project_tracks(session: Session, src_project_id: str,
                        dst_project_id: str,
                        asset_idmap: dict[str, str],
                        timeline_idmap: dict[str, str],
                        clip_idmap: dict[str, str]) -> dict[str, str]:
    """Project duplication — tracks copy under their remapped
    source/clip identities (unmapped refs carry over —
    deterministic, never dropped). Returns the old→new track id
    map so dependent documents (mask bindings) remap too."""
    track_idmap: dict[str, str] = {}
    for r in session.execute(
            select(TrackingTrack).where(
                TrackingTrack.project_id == src_project_id)
    ).scalars().all():
        new_asset = asset_idmap.get(r.source_asset_id)
        if new_asset is None:
            continue
        nid = new_id()
        meta = _spec_meta(r)
        meta["source"]["asset_id"] = new_asset
        track_idmap[r.id] = nid
        session.add(TrackingTrack(
            id=nid, project_id=dst_project_id, kind=r.kind,
            name=r.name,
            timeline_id=timeline_idmap.get(r.timeline_id),
            clip_id=clip_idmap.get(r.clip_id),
            source_asset_id=new_asset, contract=r.contract,
            enabled=r.enabled, spec_json=_spec_text(meta)))
        for o in _obs_rows(session, r.id):
            session.add(TrackingObservation(
                project_id=dst_project_id, track_id=nid,
                frame=o.frame, kind=o.kind, visible=o.visible,
                confidence=o.confidence, geom_json=o.geom_json,
                provenance_json=o.provenance_json,
                correction_id=o.correction_id))
    session.flush()
    return track_idmap


def delete_project_tracks(session: Session, project_id: str) -> None:
    """project.delete pre-cascade — the entity-store convention."""
    for r in session.execute(
            select(TrackingTrack).where(
                TrackingTrack.project_id == project_id)
    ).scalars().all():
        session.delete(r)
    session.flush()


def count_asset_tracks(session: Session, asset_id: str) -> int:
    """RESTRICT check for asset delete — a tracked source can never
    be deleted out from under its measurements."""
    return len(session.execute(
        select(TrackingTrack.id).where(
            TrackingTrack.source_asset_id == asset_id)).scalars().all())


# ── governed track ops (UCC surface) ────────────────────────────────
#
# Ops stage on a copy of the contract document — the same
# preview→approval→commit semantics as plan_follow_ops. Committed
# mutations are applied to rows exactly: corrections supersede the
# automatic row at their frame (both persist; the corrected row wins
# at eval); manual marks supersede any row at their frame.
TRACK_OP_NAMES = (
    "trk.enable", "trk.disable", "trk.name", "trk.method",
    "trk.anchor", "trk.correct", "trk.correct.move",
    "trk.correct.delete", "trk.mark", "trk.obs.clear",
    "trk.obs.clear_range", "trk.reset")

_TRACK_OP_FIELDS: dict[str, frozenset] = {
    "trk.enable": frozenset({"op"}),
    "trk.disable": frozenset({"op"}),
    "trk.name": frozenset({"op", "name"}),
    "trk.method": frozenset({"op", "method"}),
    "trk.anchor": frozenset({"op", "frame", "geometry"}),
    "trk.correct": frozenset({"op", "frame", "geometry"}),
    "trk.correct.move": frozenset({"op", "correction_id", "frame",
                                   "geometry"}),
    "trk.correct.delete": frozenset({"op", "correction_id"}),
    "trk.mark": frozenset({"op", "frame", "kind"}),
    "trk.obs.clear": frozenset({"op", "frame"}),
    "trk.obs.clear_range": frozenset({"op", "from_frame", "to_frame"}),
    "trk.reset": frozenset({"op"}),
}


def _normalize_track_op(raw: Any, idx: int) -> dict:
    if not isinstance(raw, dict):
        _fail(f"operation {idx} must be an object")
    name = raw.get("op")
    if name not in TRACK_OP_NAMES:
        _fail(f"operation {idx}: unknown track operation '{name}'")
    extra = set(raw) - _TRACK_OP_FIELDS[name]
    if extra:
        _fail(f"operation {idx}: unknown field(s) "
              + ", ".join(sorted(extra)))
    o: dict[str, Any] = {"op": name}
    if name == "trk.name":
        o["name"] = str(raw.get("name") or "")[:120]
        return o
    if name == "trk.method":
        o["method"] = raw.get("method")
        return o  # contract validation inside the staged doc
    if name in ("trk.anchor", "trk.correct"):
        o["frame"] = raw.get("frame")
        o["geometry"] = raw.get("geometry")
        return o
    if name == "trk.correct.move":
        o["correction_id"] = _op_str(raw.get("correction_id"),
                                     "correction_id")
        if raw.get("frame") is not None:
            o["frame"] = raw.get("frame")
        if raw.get("geometry") is not None:
            o["geometry"] = raw.get("geometry")
        if "frame" not in o and "geometry" not in o:
            _fail("trk.correct.move needs frame and/or geometry")
        return o
    if name == "trk.correct.delete":
        o["correction_id"] = _op_str(raw.get("correction_id"),
                                     "correction_id")
        return o
    if name == "trk.mark":
        o["frame"] = raw.get("frame")
        k = raw.get("kind")
        if k not in ("unavailable", "lost"):
            _fail("trk.mark kind must be unavailable|lost")
        o["kind"] = k
        return o
    if name == "trk.obs.clear":
        o["frame"] = raw.get("frame")
        return o
    if name == "trk.obs.clear_range":
        o["from_frame"] = raw.get("from_frame")
        o["to_frame"] = raw.get("to_frame")
        return o
    return o


def _obs_upsert(doc: dict, row: dict) -> None:
    """Replace the same-kind row at a frame in the staged doc (the
    persisted uniqueness is (track, frame, kind))."""
    doc["observations"] = [
        o for o in doc["observations"]
        if not (o["frame"] == row["frame"] and o["kind"] == row["kind"])
    ] + [row]


def _obs_delete(doc: dict, *, frame: int | None = None,
                kinds: tuple[str, ...] | None = None,
                correction_id: str | None = None,
                manual_only: bool = False,
                auto_only: bool = False) -> int:
    before = len(doc["observations"])
    def _keep(o: dict) -> bool:
        if correction_id is not None:
            return o.get("correction_id") != correction_id
        if frame is not None and o["frame"] != frame:
            return True
        if kinds is not None and o["kind"] not in kinds:
            return True
        src = (o.get("provenance") or {}).get("src")
        if manual_only and src != "manual":
            return True
        if auto_only and src != "auto":
            return True
        return False
    doc["observations"] = [o for o in doc["observations"] if _keep(o)]
    return before - len(doc["observations"])


def _stage_track_op(doc: dict, staged: dict, o: dict) -> dict:
    """Apply one normalized op to the staged document; ``staged``
    carries row-level enabled + name. Returns the effect record."""
    name = o["op"]
    src = doc["source"]
    sw, sh, sframes = src["width"], src["height"], src["frames"]
    if name in ("trk.enable", "trk.disable"):
        to = name == "trk.enable"
        before = staged["enabled"]
        staged["enabled"] = to
        return {"op": name, "action": "enable" if to else "disable",
                "before": before, "after": to,
                "note": ("enabled track participates in governed "
                         "consumers (compositing/masking bindings) — "
                         "the track itself never renders"
                         if to else
                         "disabled — observations persist, consumers "
                         "resolve neutral")}
    if name == "trk.name":
        before = staged["name"]
        staged["name"] = o["name"]
        return {"op": name, "action": "name", "before": before,
                "after": o["name"]}
    if name == "trk.method":
        try:
            m = T.validate_method(o["method"])
        except T.TrackError as exc:
            _fail(str(exc))
        before = doc["method"]
        doc["method"] = m
        return {"op": name, "action": "method", "before": before,
                "after": m}
    if name == "trk.anchor":
        try:
            af = T._int(o["frame"], "anchor.frame", 0, sframes)
            ag = T.geometry_of(doc["kind"], o["geometry"], sw, sh)
        except T.TrackError as exc:
            _fail(str(exc))
        before = doc["anchor"]
        doc["anchor"] = {"frame": af, **ag}
        return {"op": name, "action": "anchor", "before": before,
                "after": doc["anchor"]}
    if name == "trk.correct":
        try:
            f = T._int(o["frame"], "frame", 0, sframes)
            g = T.geometry_of(doc["kind"], o["geometry"], sw, sh)
        except T.TrackError as exc:
            _fail(str(exc))
        cid = new_id()
        _obs_upsert(doc, {"frame": f, "kind": "corrected",
                          "visible": True, "confidence": None,
                          "provenance": {"src": "manual"},
                          "correction_id": cid, **g})
        return {"op": name, "action": "correct", "frame": f,
                "correction_id": cid, "geometry": g}
    if name == "trk.correct.move":
        cid = o["correction_id"]
        hit = [x for x in doc["observations"]
               if x.get("correction_id") == cid
               and x["kind"] == "corrected"]
        if not hit:
            _fail(f"correction '{cid}' not found on this track")
        old = hit[0]
        f = old["frame"]
        if "frame" in o:
            try:
                f = T._int(o["frame"], "frame", 0, sframes)
            except T.TrackError as exc:
                _fail(str(exc))
        g = {k: old[k] for k in ("point", "rect") if k in old}
        if "geometry" in o:
            try:
                g = T.geometry_of(doc["kind"], o["geometry"], sw, sh)
            except T.TrackError as exc:
                _fail(str(exc))
        _obs_delete(doc, correction_id=cid)
        _obs_upsert(doc, {"frame": f, "kind": "corrected",
                          "visible": True, "confidence": None,
                          "provenance": {"src": "manual"},
                          "correction_id": cid, **g})
        return {"op": name, "action": "correct_move",
                "correction_id": cid, "before_frame": old["frame"],
                "frame": f, "geometry": g}
    if name == "trk.correct.delete":
        n = _obs_delete(doc, correction_id=o["correction_id"])
        if n == 0:
            _fail(f"correction '{o['correction_id']}' not found on "
                  "this track")
        return {"op": name, "action": "correct_delete",
                "correction_id": o["correction_id"], "removed": n}
    if name == "trk.mark":
        try:
            f = T._int(o["frame"], "frame", 0, sframes)
        except T.TrackError as exc:
            _fail(str(exc))
        # A manual mark supersedes every row at the frame — the user's
        # declared absence outranks any measurement.
        _obs_delete(doc, frame=f)
        _obs_upsert(doc, {"frame": f, "kind": o["kind"],
                          "visible": False, "confidence": None,
                          "provenance": {"src": "manual"},
                          "correction_id": None})
        return {"op": name, "action": "mark", "frame": f,
                "kind": o["kind"]}
    if name == "trk.obs.clear":
        try:
            f = T._int(o["frame"], "frame", 0, sframes)
        except T.TrackError as exc:
            _fail(str(exc))
        n = _obs_delete(doc, frame=f, manual_only=True)
        return {"op": name, "action": "obs_clear", "frame": f,
                "removed": n}
    if name == "trk.obs.clear_range":
        try:
            f0 = T._int(o["from_frame"], "from_frame", 0, sframes)
            f1 = T._int(o["to_frame"], "to_frame", 0, sframes)
        except T.TrackError as exc:
            _fail(str(exc))
        if f1 < f0:
            _fail("to_frame must be ≥ from_frame")
        n = 0
        keep = []
        for x in doc["observations"]:
            if f0 <= x["frame"] <= f1 \
                    and (x.get("provenance") or {}).get("src") == "manual":
                n += 1
                continue
            keep.append(x)
        doc["observations"] = keep
        return {"op": name, "action": "obs_clear_range",
                "from_frame": f0, "to_frame": f1, "removed": n}
    if name == "trk.reset":
        n = len(doc["observations"])
        doc["observations"] = []
        return {"op": name, "action": "reset", "removed": n}
    _fail(f"unhandled track op '{name}'")


def plan_track_ops(session: Session, row: TrackingTrack,
                   ops: list) -> dict:
    """Stage normalized track ops — the proposed doc + effects;
    nothing persists."""
    if not isinstance(ops, list) or not ops:
        _fail("operations must be a non-empty list")
    if len(ops) > DOC_MAX_OPS:
        _fail(f"at most {DOC_MAX_OPS} track operations per batch "
              f"(got {len(ops)})")
    doc = track_doc(session, row)
    staged = {"enabled": bool(row.enabled), "name": row.name}
    effects = []
    for idx, raw in enumerate(ops):
        o = _normalize_track_op(raw, idx)
        effects.append(_stage_track_op(doc, staged, o))
    doc["enabled"] = staged["enabled"]
    doc["name"] = staged["name"]
    doc["observations"] = T.canonicalize_observations(
        doc["observations"])
    try:
        doc = T.validate_track_doc(doc)
    except T.TrackError as exc:
        _fail(str(exc))
    return {"state": doc, "effects": effects}


def _persist_doc_rows(session: Session, row: TrackingTrack,
                      doc: dict) -> None:
    """Apply the staged doc's observation set to rows exactly:
    delete everything not in the staged set keyed by (frame, kind),
    upsert the rest. Correction identity rides ``correction_id`` —
    row PKs are storage, not contract identity."""
    staged_keys = {(o["frame"], o["kind"]) for o in doc["observations"]}
    existing = _obs_rows(session, row.id)
    for r in existing:
        if (r.frame, r.kind) not in staged_keys:
            session.delete(r)
    have = {(r.frame, r.kind): r for r in existing
            if (r.frame, r.kind) in staged_keys}
    for o in doc["observations"]:
        geom = {k: o[k] for k in ("point", "rect") if k in o}
        gj = json.dumps(geom, sort_keys=True)
        pj = json.dumps(o.get("provenance") or {}, sort_keys=True)
        hit = have.get((o["frame"], o["kind"]))
        if hit is None:
            session.add(TrackingObservation(
                project_id=row.project_id, track_id=row.id,
                frame=o["frame"], kind=o["kind"],
                visible=bool(o.get("visible", True)),
                confidence=o.get("confidence"),
                geom_json=gj, provenance_json=pj,
                correction_id=o.get("correction_id")))
        else:
            hit.visible = bool(o.get("visible", True))
            hit.confidence = o.get("confidence")
            hit.geom_json = gj
            hit.provenance_json = pj
            hit.correction_id = o.get("correction_id")
    session.flush()


def commit_track_ops(session: Session, row: TrackingTrack, ops: list, *,
                     command_id: str | None, summary: str
                     ) -> tuple[list[dict], list[dict]]:
    """Validate, stage and persist track ops in the caller's
    transaction, then bump the track revision once. Returns
    (effects, before_rows) — before_rows is the bounded audit
    snapshot undo restores."""
    before_rows = [_obs_row_dict(r) for r in _obs_rows(session, row.id)]
    plan = plan_track_ops(session, row, ops)
    doc = plan["state"]
    meta = _spec_meta(row)
    meta["method"] = doc["method"]
    meta["anchor"] = doc["anchor"]
    meta["extension"] = doc.get("extension") or {}
    row.spec_json = _spec_text(meta)
    row.enabled = doc["enabled"]
    row.name = doc["name"]
    _persist_doc_rows(session, row, doc)
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_track_revision(session, row, command_id=command_id,
                          summary=summary)
    return plan["effects"], before_rows


# ── results application (job proposal → committed rows) ─────────────

def proposal_sha256(proposal: dict) -> str:
    return hashlib.sha256(
        T.canonical_json(proposal).encode("utf-8")).hexdigest()


def _precheck_apply(session: Session, row: TrackingTrack,
                    job_id: str,
                    proposal_sha: str | None = None) -> dict:
    """The non-mutating half of apply_track_results' refusal matrix —
    the identical checks preview runs before approval. Returns the
    verified proposal."""
    job = session.get(GenerationJob, job_id or "")
    if job is None or job.project_id != row.project_id:
        _fail(f"job '{job_id}' not found in this project")
    if job.adapter_id != "ops.track.run":
        _fail(f"job '{job_id}' is not a tracking run")
    if job.status != "succeeded":
        _fail(f"job '{job_id}' is {job.status} — only a completed "
              "run's proposal can be applied")
    req = job.request_json or {}
    if row.id not in (req.get("track_ids") or []):
        _fail(f"job '{job_id}' did not run track '{row.id}'")
    proposals = (job.result_json or {}).get("proposals") or {}
    proposal = proposals.get(row.id)
    if proposal is None:
        _fail(f"job '{job_id}' produced no proposal for this track")
    if not isinstance(proposal, dict):
        _fail("proposal must be an object")
    if proposal.get("track_id") != row.id:
        _fail("proposal track_id does not match this track")
    body = {k: v for k, v in proposal.items()
            if k != "proposal_sha256"}
    if proposal_sha256(body) != proposal.get("proposal_sha256"):
        _fail("proposal_sha256 does not match the proposal body — "
              "refusing a tampered result")
    if proposal_sha is not None \
            and proposal_sha != proposal.get("proposal_sha256"):
        _fail("the pinned proposal_sha256 does not match this job's "
              "proposal — the result you approved is not the result "
              "on record; re-preview")
    base_rev = proposal.get("base_revision")
    if base_rev is None or int(base_rev) != int(row.revision):
        _fail(f"proposal was staged against track revision "
              f"{base_rev}, current is {row.revision} — superseded "
              "work never overwrites newer commits; re-run tracking")
    return proposal


def apply_track_results(session: Session, row: TrackingTrack, *,
                        job_id: str,
                        expected_track_revision: int | None = None,
                        proposal_sha256: str | None = None,
                        command_id: str | None = None,
                        summary: str = ""
                        ) -> tuple[dict, list[dict]]:
    """Commit a tracking run's proposal into observations.

    Refusals (never silent): the job must exist in this project, be
    done, carry an ``ops.track.run`` request covering THIS track, and
    the proposal's ``base_revision`` must equal the track's CURRENT
    revision — a run staged against older state is superseded work
    and never overwrites newer commits. Automatic rows inside the
    proposal's interval are replaced; corrected/manual rows are
    preserved exactly.

    Returns (applied_summary, before_rows)."""
    if expected_track_revision is not None \
            and expected_track_revision != row.revision:
        _fail(f"track revision conflict: expected "
              f"{expected_track_revision}, current {row.revision} — "
              "refresh and re-preview")
    proposal = _precheck_apply(session, row, job_id, proposal_sha256)
    interval = proposal.get("interval") or {}
    try:
        f0 = T._int(interval.get("from_frame"), "interval.from_frame",
                    0, int(row_spec_source(row)["frames"]))
        f1 = T._int(interval.get("to_frame"), "interval.to_frame",
                    0, int(row_spec_source(row)["frames"]))
    except T.TrackError as exc:
        _fail(str(exc))
    if f1 < f0:
        _fail("proposal interval is inverted")
    new_obs = proposal.get("observations") or []
    if not isinstance(new_obs, list):
        _fail("proposal.observations must be a list")
    doc = track_doc(session, row)
    spec = {"kind": doc["kind"], "source": doc["source"]}
    checked: list[dict] = []
    for o in new_obs:
        try:
            v = T.validate_observation(o, spec)
        except T.TrackError as exc:
            _fail(f"proposal observation invalid: {exc}")
        if v["kind"] not in T.ENGINE_KINDS:
            _fail("a run proposal may only carry automatic kinds "
                  "(observed|occluded|lost) — manual-kind rows are "
                  "user authority, never job output")
        if not (f0 <= v["frame"] <= f1):
            _fail(f"proposal row at frame {v['frame']} escapes the "
                  f"declared interval [{f0}, {f1}]")
        v["provenance"] = {**v.get("provenance", {}),
                           "src": "auto", "job_id": job_id}
        checked.append(v)
    before_rows = [_obs_row_dict(r) for r in _obs_rows(session, row.id)]
    removed = 0
    keep = []
    for o in doc["observations"]:
        if f0 <= o["frame"] <= f1 \
                and (o.get("provenance") or {}).get("src") == "auto":
            removed += 1
            continue
        keep.append(o)
    doc["observations"] = keep + checked
    doc["observations"] = T.canonicalize_observations(
        doc["observations"])
    try:
        doc = T.validate_track_doc(doc)
    except T.TrackError as exc:
        _fail(str(exc))
    _persist_doc_rows(session, row, doc)
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    _write_track_revision(session, row, command_id=command_id,
                          summary=summary or "Applied tracking results")
    return ({"applied": len(checked), "replaced_auto": removed,
             "interval": {"from_frame": f0, "to_frame": f1},
             "job_id": job_id}, before_rows)


def row_spec_source(row: TrackingTrack) -> dict:
    return (_spec_meta(row).get("source") or {})


# ── undo restore ────────────────────────────────────────────────────

def restore_track_rows(session: Session, row: TrackingTrack,
                       rows: list[dict]) -> None:
    """Undo: put the observation set back exactly — bounded by
    MAX_OBS_PER_TRACK on both sides of the snapshot."""
    if len(rows) > T.MAX_OBS_PER_TRACK:
        _fail("undo snapshot exceeds the per-track observation bound")
    for r in _obs_rows(session, row.id):
        session.delete(r)
    session.flush()
    for o in rows:
        geom = {k: o[k] for k in ("point", "rect") if k in o}
        session.add(TrackingObservation(
            project_id=row.project_id, track_id=row.id,
            frame=o["frame"], kind=o["kind"],
            visible=bool(o.get("visible", True)),
            confidence=o.get("confidence"),
            geom_json=json.dumps(geom, sort_keys=True),
            provenance_json=json.dumps(o.get("provenance") or {},
                                       sort_keys=True),
            correction_id=o.get("correction_id")))
    session.flush()
