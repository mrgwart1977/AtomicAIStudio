"""P-5 — canonical hybrid preview coverage and source selection.

`atomic-hybrid-preview/v1` is the versioned contract for the unified
hybrid preview: for each committed timeline interval it classifies
which faithful preview source may serve — original media through the
interactive composite, a verified P-3 source proxy, or a verified P-4
rendered cinematic segment — and which honest states remain
(unavailable, pending, stale, failed, unsupported).

Eligibility is canonical: the interactive composite faithfully
represents a frame only when NO committed feature escapes canvas
evaluation — an enabled clip spatial binding renders through the I5
delta program and an enabled resolved camera (clip or timeline scope)
is a post-composite stage the composite never applies. Such frames
REQUIRE the rendered preview; they are honestly unavailable until a
verified segment covers them — never silently approximated.

Selection is a pure deterministic function of (mode, interval state)
— mirrored exactly by the TypeScript presentation surface
(`hybridSelect.ts`). Semantic eligibility (this module) is distinct
from availability (verified row states), preference (the mode) and
resource admission (the bounded request path); oscillation is bounded
by the documented playback latch, not by re-decision.
"""
from __future__ import annotations

import math
from typing import Any

from app.domain import preview as pvd

CONTRACT = "atomic-hybrid-preview/v1"

#: Hybrid preview modes — presentation preferences, never timeline
#: mutations. `auto` is the recommended default.
MODES = ("auto", "original", "proxy", "rendered")
DEFAULT_MODE = "auto"

#: Selected source vocabulary.
SOURCES = ("original", "proxy", "rendered", "unavailable")

#: Rendered-coverage states per interval (at the requested profile).
RENDERED_STATES = ("ready", "generating", "failed", "stale", "missing")
#: Proxy-coverage states per interval (at the requested profile).
PROXY_STATES = ("ready", "partial", "missing", "n/a")

# Bounded playhead-aware prefetch policy (Package D) — finite limits
# the automatic orchestration may never exceed. The backend admission
# bounds (8 queued jobs, 2048 pending frames, 512/segment, 8 MiB
# request) are the outer envelope; these are the tighter client
# policy inside it.
PREFETCH_LOOKAHEAD_FRAMES = pvd.MAX_SEGMENT_FRAMES   # one window ahead
MAX_AUTO_REQUESTS = 2        # outstanding auto requests per timeline

# P-6 — preparation strategies for sustained long-form preview
# (Package D/G). `adaptive` (the recommended default) tracks the
# playhead direction: forward playback prepares ahead, reverse
# scrubbing prepares behind, and a paused/editing playhead keeps a
# small trailing margin so a resume or a short step-back does not
# re-prepare. `fixed` preserves the P-5 forward-only window. `off`
# disables automatic preparation entirely (manual renders only).
PREFETCH_STRATEGIES = ("adaptive", "fixed", "off")
DEFAULT_PREP_STRATEGY = "adaptive"
#: Trailing margin behind a paused/editing playhead under `adaptive`
#: (frames) — bounded; never applies while a direction is active.
PREFETCH_BACK_MARGIN_FRAMES = 128
#: Preparation directions the adaptive window accepts.
PREP_DIRECTIONS = ("forward", "reverse", "paused")


def contract_for(*, project_id: str, timeline_id: str,
                 timeline_revision: int, edl_sha256: str,
                 fps_num: int, fps_den: int,
                 mode: str, profile: str,
                 start_frame: int | None = None,
                 end_frame: int | None = None) -> dict[str, Any]:
    """The versioned hybrid-preview contract — finite typed validation
    of every field the request/report binds. Immutable committed-
    snapshot semantics: the contract pins the timeline revision and
    the canonical EDL sha, so pending proposals never become
    authoritative preview content."""
    errors: list[str] = []
    if mode not in MODES:
        errors.append(f"mode '{mode}' is not one of "
                      + ", ".join(MODES))
    if profile not in pvd.PROFILES:
        errors.append(f"profile '{profile}' is not one of "
                      + ", ".join(sorted(pvd.PROFILES)))
    if not (isinstance(fps_num, int) and isinstance(fps_den, int)
            and fps_num > 0 and fps_den > 0):
        errors.append("timeline frame rate is not positive")
    if not (isinstance(timeline_revision, int)
            and timeline_revision >= 0):
        errors.append("timeline_revision must be a non-negative "
                      "integer")
    if not (isinstance(edl_sha256, str) and len(edl_sha256) == 64):
        errors.append("edl_sha256 must be the 64-hex canonical "
                      "preview-doc sha")
    if start_frame is not None and not (
            isinstance(start_frame, int) and start_frame >= 0):
        errors.append("start_frame must be a non-negative integer")
    if end_frame is not None and not (
            isinstance(end_frame, int) and end_frame > 0):
        errors.append("end_frame must be a positive integer")
    if (start_frame is not None and end_frame is not None
            and end_frame <= start_frame):
        errors.append("end_frame must exceed start_frame")
    if errors:
        raise ValueError("; ".join(errors))
    out = {
        "recipe": CONTRACT,
        "project_id": str(project_id),
        "timeline_id": str(timeline_id),
        "timeline_revision": int(timeline_revision),
        "edl_sha256": edl_sha256,
        "fps_num": int(fps_num),
        "fps_den": int(fps_den),
        "mode": mode,
        "profile": profile,
    }
    if start_frame is not None:
        out["start_frame"] = int(start_frame)
    if end_frame is not None:
        out["end_frame"] = int(end_frame)
    return out


def _occ_end(clip: dict[str, Any], tl_num: int, tl_den: int) -> int:
    """Lane occupancy end — the identical ceil rule the interactive
    preview and the export planner share."""
    src = clip.get("source") or {}
    fps = ((int(src.get("fps_num") or 0))
           / max(1, int(src.get("fps_den") or 1)))
    tl_fps = tl_num / max(1, tl_den)
    ext = (int(clip.get("out_frame") or 0)
           - int(clip.get("in_frame") or 0)) * (tl_fps / fps if fps
                                               else 0)
    return int(clip.get("start_frames") or 0) + math.ceil(ext)


def _camera_enabled(cam_state: Any) -> bool:
    return bool((((cam_state or {}).get("camera")) or {})
                .get("enabled"))


def _spatial_enabled(clip: dict[str, Any]) -> bool:
    return bool((((clip.get("spatial") or {}).get("binding")) or {})
                .get("enabled"))


def select(mode: str, interval: dict[str, Any]) -> dict[str, str]:
    """The deterministic source-selection rule — a pure function of
    (mode, classified interval). Mirrored EXACTLY by
    `hybridSelect.ts#selectSource`; any rule change must land in both
    or the cross-language fixture tests fail.

    Faithfulness invariants:
    - A rendered-required interval is served ONLY by a verified
      rendered segment; every other outcome is the explicit
      `unavailable` state — never an unfaithful substitute.
    - On original-eligible intervals every preference degrades only
      to a documented faithful fallback (proxy→original,
      rendered→original); `auto` prefers verified rendered coverage
      (engine-qualified) then a fully verified proxy, then original.
    """
    if interval["requires_rendered"]:
        if interval["rendered"] == "ready":
            return {"source": "rendered",
                    "reason": "committed cinematic content requires "
                    "the rendered preview — verified segment serving"}
        return {"source": "unavailable",
                "reason": "interval requires the rendered preview "
                f"({'; '.join(interval['reasons'])}) — segment "
                f"{interval['rendered']}"}
    if mode == "auto":
        if interval["rendered"] == "ready":
            return {"source": "rendered",
                    "reason": "verified rendered coverage at this "
                    "quality — engine-qualified composite"}
        if interval["proxy"] == "ready":
            return {"source": "proxy",
                    "reason": "verified proxy coverage at this "
                    "quality — decode-efficient faithful stand-in"}
        return {"source": "original",
                "reason": "faithful interactive composite on "
                "original media"}
    if mode == "original":
        return {"source": "original",
                "reason": "original preference — faithful composite"}
    if mode == "proxy":
        if interval["proxy"] == "ready":
            return {"source": "proxy",
                    "reason": "proxy preference — verified proxy "
                    "coverage at this quality"}
        return {"source": "original",
                "reason": "proxy preference — proxy coverage "
                f"{interval['proxy']} at this quality; faithful "
                "original fallback"}
    # mode == "rendered"
    if interval["rendered"] == "ready":
        return {"source": "rendered",
                "reason": "rendered preference — verified segment "
                "coverage"}
    return {"source": "original",
            "reason": "rendered preference — coverage "
            f"{interval['rendered']}; faithful original fallback "
            "while the segment is missing"}


def _rendered_state(rows: list[dict[str, Any]], s: int, e: int,
                    profile: str) -> str:
    """Rendered coverage state of [s,e) at `profile`: a verified
    'ready' row must cover the WHOLE interval — partial coverage is
    'missing' for the uncovered part's purposes (overlap resolution
    happens at the caller's boundary split, so an interval here is
    already segment-edge aligned)."""
    covering = False
    saw = {"generating": False, "stale": False, "failed": False}
    for r in rows:
        if r.get("profile") != profile:
            continue
        if int(r["start_frame"]) >= e or int(r["end_frame"]) <= s:
            continue
        st = r.get("status")
        if st == "ready" and r.get("file_url") \
                and int(r["start_frame"]) <= s \
                and int(r["end_frame"]) >= e:
            covering = True
        elif st in saw:
            saw[st] = True
    if covering:
        return "ready"
    if saw["generating"]:
        return "generating"
    if saw["stale"]:
        return "stale"
    if saw["failed"]:
        return "failed"
    return "missing"


def interval_classes(edl: dict[str, Any],
                     seg_rows: list[dict[str, Any]],
                     proxy_rows: list[dict[str, Any]],
                     profile: str) -> list[dict[str, Any]]:
    """The canonical interval coverage map: maximal half-open global-
    frame runs with a uniform classification.

    Boundaries: 0, the visual (picture-lane) program end, every
    visible clip's occupancy edges and every segment's coverage edges
    at the profile — so each emitted interval has uniform eligible
    sources and states."""
    tb = edl.get("timebase") or {}
    tl_num = int(tb.get("num") or 0)
    tl_den = int(tb.get("den") or 0)
    track_kind = {t.get("id"): t.get("kind")
                  for t in edl.get("tracks") or []}
    track_vis = {t.get("id"): t.get("visible")
                 for t in edl.get("tracks") or []}
    tl_cam = _camera_enabled(edl.get("camera_timeline"))

    vclips: list[tuple[int, int, dict[str, Any]]] = []
    bounds: set[int] = {0}
    for c in edl.get("clips") or []:
        if track_kind.get(c.get("track_id")) == "audio" \
                or track_vis.get(c.get("track_id")) is False:
            continue
        s = int(c.get("start_frames") or 0)
        e = _occ_end(c, tl_num, tl_den)
        vclips.append((s, e, c))
        bounds.add(s)
        bounds.add(e)
    for r in seg_rows:
        if r.get("profile") != profile:
            continue
        bounds.add(int(r["start_frame"]))
        bounds.add(int(r["end_frame"]))
    if not vclips:
        return []
    program_end = max(e for _, e, _ in vclips)
    bounds.add(program_end)
    marks = sorted(b for b in bounds if 0 <= b <= program_end)

    # Ready proxies at the selected profile, by asset — the same
    # verified-row semantics the list route emits (status/file_url
    # already rewritten for stale/missing/corrupt).
    ready_proxy_assets = {
        p.get("source_asset_id") or p.get("asset_id")
        for p in proxy_rows
        if p.get("profile") == profile and p.get("status") == "ready"
        and p.get("file_url")}

    import itertools
    out: list[dict[str, Any]] = []
    for s, e in itertools.pairwise(marks):
        if e <= s:
            continue
        m = s  # classification is uniform over [s, e) — sample s
        presenting = [c for cs, ce, c in vclips if cs <= m < ce]
        reasons: list[str] = []
        if tl_cam:
            reasons.append("timeline-scope virtual camera "
                           "(post-composite stage)")
        for c in presenting:
            if _spatial_enabled(c):
                reasons.append(
                    f"spatial motion binding on clip {c['clip_id']}")
            if _camera_enabled(c.get("camera")):
                reasons.append(
                    f"enabled virtual camera on clip {c['clip_id']}")
        requires = bool(reasons)
        if requires:
            proxy_state = "n/a"
        elif not presenting:
            proxy_state = "n/a"   # gap — nothing to decode
        else:
            need = {c["asset_id"] for c in presenting}
            have = need & ready_proxy_assets
            proxy_state = ("ready" if have == need
                           else "partial" if have else "missing")
        rend = _rendered_state(seg_rows, s, e, profile)
        out.append({
            "start": s, "end": e,
            "requires_rendered": requires,
            "reasons": reasons,
            "original": "ineligible" if requires else "eligible",
            "proxy": proxy_state,
            "rendered": rend,
            "visual_clips": len(presenting),
        })
    # Merge adjacent intervals with identical classification.
    merged: list[dict[str, Any]] = []
    for iv in out:
        key = (iv["requires_rendered"], tuple(iv["reasons"]),
               iv["original"], iv["proxy"], iv["rendered"])
        if merged:
            pk = (merged[-1]["requires_rendered"],
                  tuple(merged[-1]["reasons"]),
                  merged[-1]["original"], merged[-1]["proxy"],
                  merged[-1]["rendered"])
            if pk == key:
                merged[-1]["end"] = iv["end"]
                merged[-1]["visual_clips"] = max(
                    merged[-1]["visual_clips"], iv["visual_clips"])
                continue
        merged.append(dict(iv))
    return merged


def coverage_doc(*, session, tl, storage,
                 profile: str) -> dict[str, Any]:
    """The GET preview-coverage payload — canonical classification
    plus the verbatim contract fields and the finite policy limits
    the bounded prefetch applies."""
    from sqlalchemy import select as _sel

    from app.db.models import MediaProxy, PreviewSegment
    edl = pvd.edl_for(session, tl)
    edl_sha = pvd.edl_sha(session, tl)
    segs = session.execute(
        _sel(PreviewSegment).where(
            PreviewSegment.project_id == tl.project_id,
            PreviewSegment.timeline_id == tl.id)
        .order_by(PreviewSegment.start_frame)).scalars().all()
    seg_out: list[dict[str, Any]] = []
    for row in segs:
        stale = pvd.is_stale(row, edl_sha) or row.status == "stale"
        d = pvd.out_dict(row, stale=stale)
        if row.status == "ready" and not stale \
                and pvd.verify_blob(session, storage,
                                    row.segment_sha256) != "ok":
            d["status"] = "missing"
        d["file_url"] = (
            f"/api/projects/{tl.project_id}/timelines/{tl.id}"
            f"/preview-segments/{row.id}/file"
            if row.status == "ready" and not stale
            and d["status"] == "ready" else None)
        seg_out.append(d)
    pxs = session.execute(
        _sel(MediaProxy).where(
            MediaProxy.project_id == tl.project_id)).scalars().all()
    from app.domain import proxy as pxd
    px_out: list[dict[str, Any]] = []
    for row in pxs:
        stale = pxd.is_stale(session, row)
        d = pxd.out_dict(row, stale=stale)
        if row.status == "ready" and not stale \
                and pxd.verify_blob(session, storage,
                                    row.proxy_sha256) != "ok":
            d["status"] = "missing"
        d["file_url"] = (
            f"/api/projects/{tl.project_id}/proxies/{row.id}/file"
            if row.status == "ready" and not stale
            and d["status"] == "ready" else None)
        px_out.append(d)
    intervals = interval_classes(edl, seg_out, px_out, profile)
    tb = edl.get("timebase") or {}
    return {
        "recipe": CONTRACT,
        "project_id": tl.project_id,
        "timeline_id": tl.id,
        "revision": tl.revision,
        "edl_sha256": edl_sha,
        "fps_num": int(tb.get("num") or 0),
        "fps_den": int(tb.get("den") or 0),
        "profile": profile,
        "modes": list(MODES),
        "default_mode": DEFAULT_MODE,
        "default_profile": pvd.DEFAULT_PROFILE,
        "intervals": intervals,
        "limits": {
            "max_segment_frames": pvd.MAX_SEGMENT_FRAMES,
            "max_queued_jobs": pvd.MAX_QUEUED_JOBS,
            "max_pending_frames": pvd.MAX_PENDING_FRAMES,
            "max_request_bytes": pvd.MAX_REQUEST_BYTES,
            "aggregate_cap_bytes": pvd.AGGREGATE_CAP_BYTES,
            "reserve_bytes": pvd.RESERVE_BYTES,
            "prefetch_lookahead_frames": PREFETCH_LOOKAHEAD_FRAMES,
            "max_auto_requests": MAX_AUTO_REQUESTS,
            # P-6 — sustained preparation policy surface (additive;
            # strategy 'fixed' reproduces the original forward-only
            # window exactly).
            "prefetch_strategies": list(PREFETCH_STRATEGIES),
            "default_preparation_strategy": DEFAULT_PREP_STRATEGY,
            "prefetch_back_margin_frames": PREFETCH_BACK_MARGIN_FRAMES,
            "preparation_directions": list(PREP_DIRECTIONS),
        },
    }


def preparation_window(playhead: int, direction: int = 0,
                       strategy: str = DEFAULT_PREP_STRATEGY
                       ) -> tuple[int, int] | None:
    """The half-open frame window [lo, hi) the bounded preparation
    currently covers — pure and mirrored by
    `hybridCoverage.ts#preparationWindow`.

    `direction` is the caller's current travel: +1 forward playback,
    -1 reverse scrubbing, 0 paused/editing. `adaptive` tracks it
    (forward lookahead, reverse look-behind, paused keeps the bounded
    back margin); `fixed` is the original forward-only window; `off`
    covers nothing."""
    if strategy == "off":
        return None
    if strategy == "adaptive" and direction < 0:
        return (playhead - PREFETCH_LOOKAHEAD_FRAMES, playhead)
    if strategy == "adaptive" and direction == 0:
        return (playhead - PREFETCH_BACK_MARGIN_FRAMES,
                playhead + PREFETCH_LOOKAHEAD_FRAMES)
    return (playhead, playhead + PREFETCH_LOOKAHEAD_FRAMES)


def obsolete_requests(issued: list[dict[str, int]], playhead: int,
                      direction: int = 0,
                      strategy: str = DEFAULT_PREP_STRATEGY
                      ) -> list[dict[str, int]]:
    """Issued automatic requests wholly outside the active
    preparation window — reprioritization after a seek or direction
    change leaves them obsolete; the caller cancels them through the
    governed job-cancel path. Mirrored by
    `hybridCoverage.ts#obsoleteRequests`."""
    w = preparation_window(playhead, direction, strategy)
    if w is None:
        return [dict(r) for r in issued]
    lo, hi = w
    return [dict(r) for r in issued
            if not (int(r["start_frame"]) < hi
                    and int(r["end_frame"]) > lo)]


def plan_prefetch(mode: str, intervals: list[dict[str, Any]],
                  playhead: int,
                  outstanding_frames: int = 0,
                  direction: int = 0,
                  strategy: str = DEFAULT_PREP_STRATEGY
                  ) -> list[dict[str, int]]:
    """The bounded playhead-aware prefetch plan — pure and mirrored
    by `hybridCoverage.ts#planPrefetch`.

    Priorities: (1) the interval containing the playhead, then
    (2) intervals overlapping the active preparation window in travel
    order (forward: ascending start; reverse: descending end; paused:
    ascending start). Only `rendered`-required intervals with no
    verified coverage are requested under `auto`; `rendered` mode
    additionally requests original-eligible missing coverage.
    `original`/`proxy` modes and the `off` strategy never
    auto-request. Failed/stale rows are NOT auto-retried — a failed
    generation needs an explicit user action (no automatic retries
    outside bounded policy)."""
    w = preparation_window(playhead, direction, strategy)
    if mode not in ("auto", "rendered") or w is None:
        return []
    lo, hi = w
    if outstanding_frames >= PREFETCH_LOOKAHEAD_FRAMES:
        return []
    budget = PREFETCH_LOOKAHEAD_FRAMES - outstanding_frames
    wants = {
        "auto": lambda iv: iv["requires_rendered"],
        "rendered": lambda iv: True,
    }[mode]
    targets = [iv for iv in intervals
               if iv["rendered"] in ("missing",)
               and wants(iv) and iv["end"] > lo
               and iv["start"] < hi]
    # Priority: the interval containing the playhead first, then
    # travel order (deterministic).
    targets.sort(key=lambda iv: (
        not (iv["start"] <= playhead < iv["end"]),
        -iv["end"] if direction < 0 else iv["start"]))
    reqs: list[dict[str, int]] = []
    for iv in targets:
        # The requested span is the bounded slice of (iv ∩ window)
        # nearest the playhead — forward takes the low end, reverse
        # the high end (ending at the playhead when it contains it).
        s0 = max(int(iv["start"]), lo)
        e0 = min(int(iv["end"]), hi)
        if e0 <= s0:
            continue
        if direction < 0:
            s = max(s0, e0 - pvd.MAX_SEGMENT_FRAMES, e0 - budget)
            e = e0
        else:
            s = s0
            e = min(e0, s + pvd.MAX_SEGMENT_FRAMES, s + budget)
        if e <= s or len(reqs) >= MAX_AUTO_REQUESTS:
            break
        reqs.append({"start_frame": s, "end_frame": e})
        budget -= e - s
    return reqs
