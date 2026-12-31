"""AVEP-3-I5 — canonical motion/camera rendering contract
(``i5render/v1``).

Render-side composition of the committed I1–I4 state carried by the
pinned ``ade-edl/2`` document — spatial bindings, virtual cameras and
camera-follow — evaluated through the UNCHANGED canonical evaluators
(``animation`` / ``spatial`` / ``camera`` / ``camera_follow``). This
module holds only render-boundary mechanics: document-level resolution
(the EDL equivalents of the store-layer authorities), capability
admission, resource bounds and the FFmpeg expression emission.

Evaluation order (canonical, identical to the authoring mirrors)
---------------------------------------------------------------
1. Per clip: animation channels evaluate at the clip's rendered
   frame; an enabled spatial binding's (dx, dy, rotation_delta) folds
   additively into pos_x/pos_y/rotation_deg BEFORE the canonical
   affine assembly — ``apply_spatial`` semantics, unchanged.
2. Per frame: the compositor overlays fitted/transformed clip layers
   position-ascending onto the canvas — established order preserved.
3. Per frame: the ACTIVE camera (document mirror of
   ``camera_store.timeline_camera_at`` — topmost video-lane clip
   covering the frame, its shot-scope assignment else the timeline
   fallback; gaps resolve the timeline scope) evaluates its authored
   channels at the shot-local channel frame (``t − base``; the
   follow-eval authority uses the identical base) and an enabled
   bound follow composes on it through ``camera_follow.eval_follow``
   with the same injected-authority closures:
   ``resolve_target`` (document-level mirror of
   ``camera_follow_store.resolve_clip_target`` over the pinned EDL
   state — identical result for integral positions; ``source_content``
   positions evaluate the canonical curve at the EXACT rational
   position, the documented render-boundary rule) and
   ``eval_authored``. The result is the composed six-param camera
   state → ``camera_matrix`` → INVERTED for the geq inverse-affine
   sampling pass applied to the composited frame (screen pixel ←
   comp pixel, outside-comp → black).
4. Follow ``status``: ``resolved`` → composed params; ``unavailable``
   → authored passthrough (canonical "(0,0) → exact legacy");
   ``refused`` → plan-time refusal (a committed fallback='refuse'
   spec whose target cannot resolve is committed-unrenderable
   state — fail closed, never ffmpeg guessing).

Frame identities
----------------
* ``cf`` — clip-local frame (rebased per stage via ``anim_cf0``).
* ``channel_frame`` — shot-local = ``t − base`` where ``base`` is the
  DRIVING clip's ``start_frames`` (0 when the timeline fallback
  covers a gap frame) — mirrors ``timeline_camera_at``.
* ``t`` — absolute timeline frame = ``N + tl_frame_origin``; staged
  windows carry the origin so every evaluation reconstructs on the
  absolute domain — EMA/dead-zone/hold state NEVER resets at a stage
  boundary (the window [t−W, t] is rebuilt from the document at every
  evaluated frame, identical for direct, staged, seek or reverse
  order).

Resource bounds (declared, finite — Package G grounds them)
-----------------------------------------------------------
* ``CAMERA_EXPR_BUDGET`` — emitted camera expression text per render
  stage, parity with ``anim_render.EXPR_BUDGET`` (512 KiB). Stages
  longer than ``CAMERA_STAGE_MAX_FRAMES`` timeline frames when a
  camera is active are refused at admission and the staged path's
  ``max_frames`` bound keeps every emitted table inside budget.
* ``RENDER_CAMERA_WORK_MAX`` — aggregate camera/follow evaluation
  units across a plan (one unit ≈ one target resolution or one
  authored-camera evaluation inside the bounded reconstruction
  window). Refused beyond — an actionable split/simplify message,
  never an unbounded plan-time evaluation.
* Per-clip spatial rendering contributes evaluated-frame leaves under
  the SAME ``anim_render.ANIM_EVAL_FRAMES`` bound the animation
  channels already honor (the mechanism is identical — the bound's
  protective intent is preserved, not weakened).
"""
from __future__ import annotations

import math
from fractions import Fraction

from app.domain import anim_render
from app.domain import animation as A
from app.domain import camera as C
from app.domain import camera_follow as F
from app.domain import track_camera as TC
from app.domain import spatial as S

RENDER_CONTRACT = "i5render/v1"

#: Camera expression text bound per render stage — parity with
#: anim_render.EXPR_BUDGET (the emitted geq expressions live in the
#: same filter-script file; the bound's protective intent is kept).
CAMERA_EXPR_BUDGET = anim_render.EXPR_BUDGET

#: Worst emitted table size per rendered camera frame — six inverse-
#: affine coefficients, each a balanced if(lt()) leaf (~30 chars of
#: const + node overhead), inlined once for the bounds guard and once
#: per geq plane expression (~8 emissions), plus the geq wrapper.
#: Measured worst ≈1078 chars/frame on a fully-varying follow program;
#: 2048 keeps a stage at this cap inside CAMERA_EXPR_BUDGET with real
#: headroom.
_CAMERA_CHARS_PER_FRAME = 2048
CAMERA_STAGE_MAX_FRAMES = CAMERA_EXPR_BUDGET // _CAMERA_CHARS_PER_FRAME

#: Aggregate camera/follow evaluation units admitted per render plan —
#: the plan-time reconstruction work bound (Package G). A unit is one
#: resolve_target or eval_authored call inside eval_follow's bounded
#: window, plus one authored eval per rendered frame. 4 Mi units
#: comfortably admit a 60 s / 30 fps program with smoothing windows
#: (~1.1 M) while refusing pathological work honestly.
RENDER_CAMERA_WORK_MAX = 1 << 22


def _fail(msg: str) -> None:
    raise ValueError(msg)


# ── document-level authorities ───────────────────────────────────────
#
# The pinned EDL carries every authority the store-layer evaluators
# consult: clip occupancy/geometry, track visibility/position, the
# resolved per-clip and timeline camera states, the bound follow specs
# and (AVEP-3-I5) the pinned path geometry. These mirrors reproduce
# the store semantics field-for-field so the rendered result is the
# canonical result — where a position is integral the values are
# byte-identical to the DB authorities.


def _clip_extent(c: dict) -> Fraction:
    return Fraction(int(c["timeline_frames"]["num"]),
                    int(c["timeline_frames"]["den"]))


def resolve_active(ctx: dict, tl_frame: int) -> dict:
    """Document mirror of ``camera_store.timeline_camera_at``: the
    topmost video-lane clip covering ``tl_frame`` (track position,
    then start, then id — compositor draw order) supplies the driving
    clip and its resolved camera state; a frame covered by no video
    clip falls back to the timeline-scope state. The channel base is
    the driving clip's start (0 for the fallback)."""
    track_pos = {t["id"]: int(t.get("position") or 0)
                 for t in ctx["tracks"].values()
                 if t.get("kind") == "video"}
    best = None
    for c in ctx["clips"]:
        tid = c.get("track_id")
        if tid not in track_pos:
            continue
        s = Fraction(int(c["start_frames"]))
        e = s + _clip_extent(c)
        if s <= tl_frame < e:
            key = (track_pos[tid], int(c["start_frames"]),
                   str(c["clip_id"]))
            if best is None or key > best[0]:
                best = (key, c)
    if best is None:
        st = ctx.get("camera_timeline") or {}
        return {"clip": None, "camera_state": st,
                "base": 0, "channel_frame": tl_frame}
    clip = best[1]
    base = int(clip["start_frames"])
    return {"clip": clip,
            "camera_state": clip.get("camera") or {},
            "base": base, "channel_frame": tl_frame - base}


def _path_doc(ctx: dict, path_id) -> S.SpatialPathDoc | None:
    """Pinned geometry for a referenced path — an ABSENT pin is inert
    (mirrors ``_path_doc_for``'s dangling-ref → None); a malformed pin
    fails closed exactly like the store's malformed stored geometry."""
    doc = (ctx.get("paths") or {}).get(path_id)
    if doc is None:
        return None
    try:
        return S.parse_path_geometry(doc)
    except S.SpatialError as exc:
        _fail(f"pinned spatial path {path_id}: {exc}")


def _clip_params(c: dict, cf: int, tl_fps: Fraction) -> dict:
    """The clip's canonical transform params at clip-local frame
    ``cf`` — document mirror of ``anim_store.eval_clip_transform``
    through the EDL's committed channel state. ``source_content``
    channels evaluate at the EXACT rational source position (render
    semantics; integral positions are identical to the store eval)."""
    out = dict(A.NEUTRAL)
    anim = c.get("animation") or {}
    channels = anim_render.parse_channels(anim, c["clip_id"])
    origins = anim_render.channel_origins(anim)
    src = c.get("source") or {}
    src_fps = Fraction(int(src.get("fps_num") or tl_fps.numerator),
                       int(src.get("fps_den") or tl_fps.denominator))
    in_f = int(c.get("in_frame") or 0)
    for param, ch in channels.items():
        if not ch.enabled or not ch.keys:
            out[param] = anim_render._static(ch)
            continue
        if ch.time_domain == "clip_local":
            out[param] = A.evaluate_at(ch, cf - origins.get(param, 0))
        elif ch.time_domain == "source_content":
            out[param] = A.evaluate_at(
                ch, in_f + Fraction(cf) * src_fps / tl_fps)
        else:
            out[param] = anim_render._static(ch)
    return out


def make_target_resolver(ctx: dict, comp_w: float, comp_h: float,
                         tl_fps: Fraction):
    """Document-level ``resolve_target(clip_id, tl_frame)`` — mirrors
    ``camera_follow_store.resolve_clip_target``: availability
    (exists/this-timeline → visible track → frame inside occupancy),
    then the evaluated anchor position + transformed fitted bounds in
    composition space."""
    clip_map = {c["clip_id"]: c for c in ctx["clips"]}
    track_vis = {t["id"]: bool(t.get("visible", True))
                 for t in ctx["tracks"].values()}

    def resolve(clip_id: str, tl_frame: int) -> dict:
        c = clip_map.get(clip_id)
        if c is None:
            return {"available": False, "reason": "missing_or_foreign",
                    "x": None, "y": None, "bounds": None}
        if not track_vis.get(c.get("track_id") or "", False):
            return {"available": False, "reason": "invisible_track",
                    "x": None, "y": None, "bounds": None}
        occ_end = Fraction(int(c["start_frames"])) + _clip_extent(c)
        cf = tl_frame - int(c["start_frames"])
        if cf < 0 or tl_frame >= occ_end:
            return {"available": False, "reason": "out_of_range",
                    "x": None, "y": None, "bounds": None}
        params = _clip_params(c, cf, tl_fps)
        b = ((c.get("spatial") or {}).get("binding")) or {}
        if b.get("enabled"):
            pdoc = _path_doc(ctx, b.get("path_id"))
            if pdoc is None:
                _fail(f"follow target clip {clip_id}: enabled spatial "
                      "binding's path geometry is not pinned in the "
                      "document")
            dom = b.get("time_domain", "clip_local")
            if dom == "clip_local":
                bf = cf - int(b.get("origin_tl_frames") or 0)
                st = b
            elif dom == "source_content":
                src = c.get("source") or {}
                src_fps = Fraction(
                    int(src.get("fps_num") or tl_fps.numerator),
                    int(src.get("fps_den") or tl_fps.denominator))
                bf = (Fraction(int(c.get("in_frame") or 0))
                      + Fraction(cf) * src_fps / tl_fps)
                st = b
            else:  # reserved domains — static progress only
                bf = int(b.get("origin_tl_frames") or 0)
                st = dict(b)
                st["keys"] = []
            params = S.apply_spatial(
                params, S.binding_effect(pdoc, st, bf))
        src_w = int((c.get("source") or {}).get("width") or 0)
        src_h = int((c.get("source") or {}).get("height") or 0)
        if src_w <= 0 or src_h <= 0:
            fw = fh = 0
        else:
            fw, fh = anim_render.fit_dims(src_w, src_h,
                                          int(comp_w), int(comp_h))
        bx, by = (comp_w - fw) / 2.0, (comp_h - fh) / 2.0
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

    return resolve


def frame_camera_params(ctx: dict, tl_frame: int, comp_w: float,
                        comp_h: float, tl_fps: Fraction,
                        resolver, track_resolver=None
                        ) -> dict[str, float] | None:
    """The composed camera params at absolute timeline frame
    ``tl_frame`` — ``camera_matrix``-ready, or None when no enabled
    camera covers the frame (neutral). Follow ``refused`` and
    tracking-camera ``refused``/``stale`` are committed-unrenderable
    states → plan-time failure."""
    res = resolve_active(ctx, tl_frame)
    st = res["camera_state"] or {}
    cam = st.get("camera") or {}
    if not cam.get("enabled"):
        return None
    spec = cam.get("spec") or {}
    base = res["base"]
    cam_pd = _path_doc(ctx, (spec.get("path") or {}).get("path_id"))

    def authored(i: int) -> dict[str, float]:
        return C.eval_camera(spec, i - base, path_doc=cam_pd)["params"]

    fol = st.get("follow") or {}
    work = 1  # one authored evaluation at the output frame
    if fol.get("enabled"):
        fol_spec = fol.get("spec") or {}
        f_pd = _path_doc(ctx,
                         (fol_spec.get("path") or {}).get("path_id"))
        r = F.eval_follow(
            fol_spec, tl_frame, resolve_target=resolver,
            eval_authored=authored, comp_w=comp_w, comp_h=comp_h,
            fps=float(tl_fps), path_doc=f_pd)
        work += int((r.get("diagnostics") or {}).get("work") or 0)
        if r["status"] == "refused":
            _fail(f"camera follow '{fol.get('id')}' cannot resolve a "
                  f"required target at timeline frame {tl_frame} "
                  f"({r.get('reason') or 'refused'}) — fallback is "
                  "'refuse'")
        if r["status"] == "resolved":
            return {"params": r["params"], "work": work}
    # AVEP-4-I3 — a committed enabled tracking-camera binding composes
    # on the authored camera through the SAME slot the follow uses
    # (mutual exclusion is enforced at enable time — both can never be
    # enabled on one camera). timeline_id scoping: a binding scoped
    # to a different timeline is inert here (declared, deterministic).
    tc = st.get("trackcamera") or {}
    if tc.get("enabled") and track_resolver is not None:
        tc_tl = tc.get("timeline_id")
        if tc_tl is not None and tc_tl != ctx.get("timeline_id"):
            pass  # scoped to another timeline — inert, honest
        else:
            import functools
            tc_spec = tc.get("spec") or {}
            resolve = functools.partial(
                track_resolver,
                conf_min=(tc_spec.get("confidence") or {})
                .get("min", 0.0))
            r = TC.eval_trackcamera(
                tc_spec, tl_frame, resolve_obs=resolve,
                eval_authored=authored, comp_w=comp_w, comp_h=comp_h,
                fps=float(tl_fps))
            work += int((r.get("diagnostics") or {}).get("work") or 0)
            if r["status"] in ("refused", "stale"):
                _fail(f"tracking-camera binding '{tc.get('id')}' "
                      f"cannot resolve at timeline frame {tl_frame} "
                      f"({r.get('reason') or r['status']}) — the "
                      "committed policy refuses")
            if r["params"] is not None:
                return {"params": r["params"], "work": work}
    a = authored(tl_frame)
    return {"params": a, "work": work}


def make_track_resolver(ctx: dict, comp_w: float, comp_h: float,
                        tl_fps: Fraction):
    """Document-level ``resolve_obs(target, tl_frame, conf_min=…)`` —
    the render mirror of ``track_camera_store.resolve_obs_target``
    over the pinned EDL: clip association → lane visibility →
    occupancy → exact source frame → pinned ``atomic-track/v1``
    evaluation → eligibility → source-pixel → comp-space mapping
    through the document's evaluated clip transform chain. Identical
    math to the store mirror; only the pinned document differs. The
    binding's confidence gate arrives per call (it is spec-level, not
    target-level)."""
    from app.domain import tracking as T
    clip_map = {c["clip_id"]: c for c in ctx["clips"]}
    track_vis = {t["id"]: bool(t.get("visible", True))
                 for t in ctx["tracks"].values()}
    track_docs = ctx.get("trackcamera_tracks") or {}

    def resolve(target: dict, tl_frame: int, *,
                conf_min: float = 0.0) -> dict:
        tid = target.get("track_id")
        tdoc = track_docs.get(tid)
        if tdoc is None:
            return {"valid": False, "state": "missing",
                    "reason": "track not pinned in the document "
                              "(unresolvable at commit)",
                    "confidence": None, "kind": None,
                    "src_frame": None, "x": None, "y": None,
                    "bounds": None}
        clip_id = target.get("clip_id") or tdoc.get("clip_id")
        c = clip_map.get(clip_id)
        if c is None:
            return {"valid": False, "state": "out_of_range",
                    "reason": "bound clip unavailable on this "
                              "timeline", "confidence": None,
                    "kind": None, "src_frame": None, "x": None,
                    "y": None, "bounds": None}
        if not track_vis.get(c.get("track_id") or "", False):
            return {"valid": False, "state": "out_of_range",
                    "reason": "bound clip's lane is hidden",
                    "confidence": None, "kind": None,
                    "src_frame": None, "x": None, "y": None,
                    "bounds": None}
        occ_end = Fraction(int(c["start_frames"])) + _clip_extent(c)
        cf = tl_frame - int(c["start_frames"])
        if cf < 0 or tl_frame >= occ_end:
            return {"valid": False, "state": "out_of_range",
                    "reason": "timeline frame outside clip occupancy",
                    "confidence": None, "kind": None,
                    "src_frame": None, "x": None, "y": None,
                    "bounds": None}
        src_fps = Fraction(
            int((c.get("source") or {}).get("fps_num")
                or tl_fps.numerator),
            int((c.get("source") or {}).get("fps_den")
                or tl_fps.denominator))
        src_rel = Fraction(cf) * src_fps / tl_fps
        src_frame = int(c.get("in_frame") or 0) + int(src_rel)
        if src_frame < int(c.get("in_frame") or 0) \
                or src_frame >= int(c.get("out_frame") or 0):
            return {"valid": False, "state": "out_of_range",
                    "reason": "timeline frame maps outside the "
                              "clip's source range",
                    "confidence": None, "kind": None,
                    "src_frame": int(src_frame), "x": None,
                    "y": None, "bounds": None}
        obs = T.eval_observation(tdoc, src_frame)
        st = TC.observation_state(
            obs, conf_min=conf_min,
            pinned_revision=target.get("track_revision"),
            current_revision=tdoc.get("revision"))
        if not st["valid"]:
            st.update({"reason": f"observation {st['state']} at "
                               f"source frame {src_frame}",
                       "src_frame": src_frame, "x": None, "y": None,
                       "bounds": None})
            return st
        geom = {"point": obs["point"]} if obs.get("point") is not None \
            else {"rect": obs["rect"]} if obs.get("rect") is not None \
            else None
        if geom is None:
            return {"valid": False, "state": st["state"],
                    "reason": "eligible observation carries no "
                              "geometry",
                    "confidence": st["confidence"], "kind": st["kind"],
                    "src_frame": src_frame, "x": None, "y": None,
                    "bounds": None}
        params = _clip_params(c, cf, tl_fps)
        b = ((c.get("spatial") or {}).get("binding")) or {}
        if b.get("enabled"):
            pdoc = _path_doc(ctx, b.get("path_id"))
            if pdoc is None:
                _fail(f"trackcamera target clip {clip_id}: enabled "
                      "spatial binding's path geometry is not "
                      "pinned in the document")
            dom = b.get("time_domain", "clip_local")
            if dom == "clip_local":
                bf = cf - int(b.get("origin_tl_frames") or 0)
                stg = b
            elif dom == "source_content":
                bf = (Fraction(int(c.get("in_frame") or 0))
                      + Fraction(cf) * src_fps / tl_fps)
                stg = b
            else:  # reserved domains — static progress only
                bf = int(b.get("origin_tl_frames") or 0)
                stg = dict(b)
                stg["keys"] = []
            params = S.apply_spatial(
                params, S.binding_effect(pdoc, stg, bf))
        src_w = int((c.get("source") or {}).get("width") or 0)
        src_h = int((c.get("source") or {}).get("height") or 0)
        if src_w <= 0 or src_h <= 0:
            return {"valid": False, "state": st["state"],
                    "reason": "source geometry unmeasurable — "
                              "mapping refuses closed",
                    "confidence": st["confidence"], "kind": st["kind"],
                    "src_frame": src_frame, "x": None, "y": None,
                    "bounds": None}
        fw, fh = anim_render.fit_dims(src_w, src_h, int(comp_w),
                                      int(comp_h))
        scale = fw / src_w
        bx, by = (comp_w - fw) / 2.0, (comp_h - fh) / 2.0
        m = A.transform_matrix(params, fw, fh)

        def _map(x: float, y: float) -> tuple[float, float]:
            px, py = A.apply_matrix(m, x * scale, y * scale)
            return (px + bx, py + by)

        bounds = None
        if "rect" in geom:
            r = geom["rect"]
            pts = [_map(r[0], r[1]), _map(r[0] + r[2], r[1]),
                   _map(r[0] + r[2], r[1] + r[3]),
                   _map(r[0], r[1] + r[3])]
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

    return resolve


_IDENTITY_INV = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)


def program_camera(plan: dict, ctx: dict, canvas: dict,
                   tl_fps: Fraction) -> dict | None:
    """Evaluate the whole program's camera state — the admission scan
    AND the render authority: per absolute timeline frame the composed
    params → forward matrix → exact inverse (screen→comp sampling
    affine (a, b, c, d, e, f) where screen = (a·x + c·y + e,
    b·x + d·y + f)). Returns {``frames``: [(inv, params)], ``work``,
    ``active``} or None when no enabled camera exists anywhere in the
    document (neutral — byte-identical legacy path preserved).

    Fails at plan time on: follow 'refuse' frames, missing pinned
    geometry for enabled camera path-bindings and aggregate eval-work
    overflow."""
    has_cam = False
    for c in ctx["clips"]:
        if (((c.get("camera") or {}).get("camera")) or {}).get(
                "enabled"):
            has_cam = True
            break
    if not has_cam:
        has_cam = bool((((ctx.get("camera_timeline") or {})
                        .get("camera")) or {}).get("enabled"))
    if not has_cam:
        return None
    comp_w = float(canvas["width"])
    comp_h = float(canvas["height"])
    n_frames = math.ceil(plan["program_frames"])
    resolver = make_target_resolver(ctx, comp_w, comp_h, tl_fps)
    # AVEP-4-I3 — the track-observation resolver is only built when a
    # committed enabled binding exists (the pinned docs live on the
    # document context); conf_min is per-binding so the resolver
    # reads it from each evaluated spec through the closure below.
    has_tc = any((((c.get("camera") or {}).get("trackcamera")) or {})
                 .get("enabled") for c in ctx["clips"]) or bool(
        (((ctx.get("camera_timeline") or {}).get("trackcamera"))
         or {}).get("enabled"))
    track_resolver = make_track_resolver(
        ctx, comp_w, comp_h, tl_fps) if has_tc else None
    frames: list[tuple] = []
    work = 0
    for t in range(n_frames):
        r = frame_camera_params(ctx, t, comp_w, comp_h, tl_fps,
                                resolver,
                                track_resolver=track_resolver)
        work += 1 if r is None else r["work"]
        if work > RENDER_CAMERA_WORK_MAX:
            _fail(f"camera/follow evaluation exceeds the "
                  f"{RENDER_CAMERA_WORK_MAX} aggregate work bound at "
                  f"timeline frame {t} — split the export or simplify "
                  "the follow configuration")
        if r is None or r["params"] is None:
            frames.append((_IDENTITY_INV, None))
            continue
        m = C.camera_matrix(r["params"], comp_w, comp_h)
        try:
            inv = C.invert_matrix(m)
        except C.CameraError:
            _fail(f"camera matrix is singular at timeline frame {t} "
                  "— a collapsed view cannot be rendered")
        frames.append((inv, r["params"]))
    return {"frames": frames, "work": work,
            "active": any(inv != _IDENTITY_INV for inv, _ in frames)}


# ── capability admission ─────────────────────────────────────────────
#
# Admission surfaces live where the state is evaluated: per-clip
# spatial bindings admit in ``anim_render.check_clip_renderable``
# (pinned geometry required — the store layer's ``_path_row`` raises
# on the same dangling reference); camera/follow state admits inside
# ``program_camera``'s per-frame evaluation (follow 'refuse' frames,
# singular matrices, aggregate work overflow). A dangling camera or
# follow path reference stays INERT — the canonical rule
# (``_path_doc_for`` → None → no path contribution), never a
# rendered difference from the committed preview semantics.


# ── FFmpeg emission — post-composite inverse-affine camera pass ──────


def _ranges(frames: list, origin: int) -> list[tuple[int, tuple]]:
    """Run-length compression of per-frame inverse affines — exact
    equality collapses static runs and camera cuts into one leaf per
    boundary (O(log n) lookup, compact static programs). Keys are
    ABSOLUTE timeline frames (origin + local index) so a stage's
    table addresses the global domain."""
    out: list[tuple[int, tuple]] = []
    for i, (inv, _p) in enumerate(frames):
        if not out or out[-1][1] != inv:
            out.append((origin + i, inv))
    return out


def _coef_table(frames: list, idx: int, key: str, origin: int) -> str:
    vals = [(i, anim_render._num(inv[idx]))
            for i, inv in _ranges(frames, origin)]
    if len(vals) == 1:
        return vals[0][1]
    return anim_render._bst(vals, key)


def camera_chain(plan: dict, cam_eval: dict, canvas: dict) -> str | None:
    """The post-composite camera filter segment (after the overlay
    chain), or None when the evaluated camera is identity on every
    rendered frame — byte-identical legacy output preserved.

    ``cam_eval`` is the FULL-program evaluation (plan
    ``"camera_eval"``); the stage's slice is selected by
    ``tl_frame_origin`` + ``program_frames`` so every table key stays
    on absolute timeline frames — no segment-local reset.

    Mechanics: the composited frame is remapped by ONE ``geq`` whose
    per-pixel sampling expression is the per-frame INVERSE camera
    affine (screen (X,Y) samples the comp buffer at
    (A(n)·X + C(n)·Y + E(n), B(n)·X + D(n)·Y + F(n))). Out-of-comp
    samples are explicit black — the composition exists only inside
    its rect; a zoomed-out frame reveals void, not edge smear."""
    origin = int(plan.get("tl_frame_origin") or 0)
    span = math.ceil(plan["program_frames"])
    frames = cam_eval["frames"][origin:origin + span]
    if all(inv == _IDENTITY_INV for inv, _p in frames):
        return None
    key = "N" if origin == 0 else f"(N+{origin})"
    # invert_matrix returns the screen→comp affine in the same
    # (a, b, tx, c, d, ty) layout apply_matrix uses:
    #   comp_x = a·X + b·Y + tx ; comp_y = c·X + d·Y + ty.
    a = _coef_table(frames, 0, key, origin)
    b = _coef_table(frames, 1, key, origin)
    tx = _coef_table(frames, 2, key, origin)
    cc = _coef_table(frames, 3, key, origin)
    d = _coef_table(frames, 4, key, origin)
    ty = _coef_table(frames, 5, key, origin)
    ix = f"({a})*X+({b})*Y+({tx})"
    iy = f"({cc})*X+({d})*Y+({ty})"
    w, h = canvas["width"], canvas["height"]
    guard = f"between({ix},0,{w - 1})*between({iy},0,{h - 1})"
    expr = (f"format=rgba,"
            f"geq=r='if({guard},r({ix},{iy}),0)'"
            f":g='if({guard},g({ix},{iy}),0)'"
            f":b='if({guard},b({ix},{iy}),0)'"
            f":a='255'")
    if len(expr) > CAMERA_EXPR_BUDGET:
        _fail(f"camera expression is {len(expr)} chars — exceeds the "
              f"{CAMERA_EXPR_BUDGET}-char render bound; the program "
              "must render through bounded stages")
    return expr
