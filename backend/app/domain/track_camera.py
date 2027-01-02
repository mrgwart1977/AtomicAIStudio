"""AVEP-4-I3 — canonical tracking-camera binding contract
(``trackcamera/v1``).

A deterministic 2D composition-space tracking-assisted camera engine
layered on the I3 virtual camera and EXTENDING the Wave 3
``camerafollow/v1`` authority — never duplicating it. The camera's
look-at is driven by CANONICAL TRACKING OBSERVATIONS
(``atomic-track/v1``): committed, corrected or policy-derived rows on
tracked targets bound to timeline clips. No visual inference at
evaluation time — observations are authored data; a track identity is
never substituted and an unavailable observation is never invented.

Authority split (identical to camerafollow's mirrors)
----------------------------------------------------
* This module (contract) — spec validation + the bounded-history
  deterministic evaluator. Pure: no DB, no clocks, no IO.
* ``track_camera_store`` — persistence, command staging and the
  document-level observation resolver (clip occupancy → exact
  source-frame identity → ``tracking.eval_observation`` → eligibility
  policy → source-pixel → composition-space mapping through the
  unchanged animation/spatial authorities).
* ``motion_render`` — the render-path mirror resolver over the pinned
  export document.

Canonical composition order (Package G precedence, made exact)
--------------------------------------------------------------
For a driving clip at timeline frame ``t`` (channel frame ``f``):

    1. authored virtual camera resolves (channels + embedded path —
       unchanged I3 authority)
    2. canonical tracking target resolution: per declared target the
       clip-bound track's source frame is computed exactly and the
       authoritative/derived observation evaluated; eligibility policy
       (kind + visibility + confidence + revision pin) decides whether
       the observation contributes
    3. requested composition + adaptive framing: per-target anchor
       points → weighted centroid → group bounds; composition preset /
       custom anchor, headroom (qualified region geometry or authored
       anchor only), lead room (qualified motion direction or authored
       direction), safe-margin constraint
    4. deterministic smoothing and motion constraints over the bounded
       reconstruction window: dead-zone gating → EMA
       (α = 1−exp(−1/(τ·fps)), the Wave 3 semantics verbatim) →
       damping → speed clamp → acceleration clamp
    5. tracking-assisted contribution composes additively on the
       authored camera: cx = mask_x·(D.x − W/2)·strength + A.cx
    6. explicit manual overrides: binding override (dx/dy/zoom_scale)
       and authored camera keyframes — a manual camera correction is
       higher authority and never feeds back into tracking state
    7. final canonical params → camera_matrix → post-composite
       inverse-affine pass (unchanged I5 renderer)

Determinism
-----------
Evaluation is a pure function of (spec, resolved observation
sequences, authored params, frame): every call reconstructs the
identical bounded window [t−W, t]. Identical results under sequential
playback, direct seek, reverse, random order, repeated evaluation,
scrubbing, staged export and fractional frame rates. History never
replays from frame 0: the window caps at HISTORY_MAX_FRAMES and the
aggregate per-call resolver/eval budget at TRACK_EVAL_LIMIT;
truncation is disclosed in diagnostics (geometric EMA decay bounds
the residual).

Missing-observation policies (Package F)
----------------------------------------
Per-frame, the composite needs ≥ ``loss.min_valid_targets`` valid
contributions AND every ``required`` target valid; otherwise:

* ``hold_last`` — the last VALID qualified camera contribution is held
  (bounded by ``loss.hold_max_frames`` within the window). A hold never
  creates an observation.
* ``authored`` — the tracking contribution is zero: the authored
  camera stands alone (status stays honest — never claimed as
  tracking output).
* ``refuse`` — typed refusal (status "refused"); the render path
  fails closed at admission.

On reacquisition the held contribution blends to the new resolved
position over ``loss.reacquire_frames`` — a deterministic linear
transition, never a snap and never an identity reassignment.

Point/region honesty (Packages B/C/E)
--------------------------------------
A point observation contributes a position constraint only — never an
invented width/height. Region observations contribute qualified
bounds. Mixed groups disclose which targets contribute actual region
bounds vs point constraints; group zoom uses only qualified region
extent. Point-only groups make region-derived adaptive zoom honestly
unavailable (inert + reported), while position follow and authored
zoom stay fully supported.
"""
from __future__ import annotations

import math
from typing import Any, Callable

from app.domain import animation as A
from app.domain import camera_follow as F
from app.domain import tracking as T

CONTRACT = "trackcamera/v1"
SCHEMA_VERSION = 1

ABS_TOL = F.ABS_TOL
REL_TOL = F.REL_TOL

COMPOSITION_PRESETS = ("center", "left_third", "right_third",
                       "upper_third", "lower_third", "custom",
                       "group_center", "safe")
LOSS_POLICIES = ("hold_last", "authored", "refuse")
REVISION_POLICIES = ("report", "strict")
HEADROOM_MODES = ("none", "fraction", "anchor")
LEAD_MODES = ("none", "auto", "authored")
AXES = ("both", "x", "y")

# ── finite resource bounds (§20 prospective ceilings) ──────────────
TRACK_MAX_TARGETS = 32             # per-binding target ceiling
TRACK_MAX_SPEC_BYTES = 65536       # serialized binding configuration
HISTORY_MAX_FRAMES = F.HISTORY_MAX_FRAMES   # 4,096 — shared semantics
TRACK_EVAL_LIMIT = F.FOLLOW_EVAL_LIMIT      # 8,192 aggregate budget
TAU_MAX_SECONDS = F.TAU_MAX_SECONDS
COORD_BOUND = F.COORD_BOUND
MAX_REACQUIRE_FRAMES = T.MAX_REACQUIRE
MAX_HOLD_FRAMES = HISTORY_MAX_FRAMES
MAX_SPEED = 1.0e6                  # comp px/s translational bound
MAX_ACCEL = 1.0e6                  # comp px/s² bound
ZOOM_BOUND = F.COORD_BOUND and 1.0e4
MAX_SAFE_MARGIN = 0.49             # normalized fraction per axis

# Eligibility: observation kinds that may drive a tracking camera —
# real measurements and policy-derived rows only; lost/occluded/
# unavailable never contribute a position (declared states).
ELIGIBLE_KINDS = ("observed", "corrected", "interpolated",
                  "predicted")


class TrackCameraError(A.AnimError):
    """Tracking-camera contract violation — same 422 family as
    FollowError/CameraError/AnimError through the store layer."""


def _fail(msg: str) -> None:
    raise TrackCameraError(msg)


def _finite(v: Any, name: str, lo: float | None = None,
            hi: float | None = None) -> float:
    try:
        f = A._finite_number(v, name)
    except A.AnimError as exc:
        _fail(str(exc))
    if lo is not None and f < lo:
        _fail(f"{name} {f} below minimum {lo}")
    if hi is not None and f > hi:
        _fail(f"{name} {f} above maximum {hi}")
    return f


def _int(v: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        _fail(f"{name} must be an integer")
    if not lo <= v <= hi:
        _fail(f"{name} {v} outside [{lo}, {hi}]")
    return v


def _bool(v: Any, name: str) -> bool:
    if not isinstance(v, bool):
        _fail(f"{name} must be a boolean")
    return v


def _enum(v: Any, name: str, allowed: tuple) -> str:
    if v not in allowed:
        _fail(f"{name} must be one of " + ", ".join(allowed))
    return v


def _opt_f(v: Any, name: str, lo: float, hi: float
           ) -> float | None:
    if v is None:
        return None
    return _finite(v, name, lo=lo, hi=hi)


def _opt_int(v: Any, name: str, lo: int, hi: int) -> int | None:
    if v is None:
        return None
    return _int(v, name, lo, hi)


def _id_str(v: Any, name: str) -> str:
    if not isinstance(v, str) or not v or len(v) > 80:
        _fail(f"{name} must be a non-empty string ≤80 chars")
    return v


# ── spec validation ────────────────────────────────────────────────
#
# Persisted shape (all groups normalized, canonical order):
#   {"version": 1,
#    "targets": [{"track_id": str, "clip_id": str|null,
#                 "weight": f, "priority": int, "required": bool,
#                 "anchor": {"u": f, "v": f},
#                 "track_revision": int|null}],
#    "window": {"from_frame": int|null, "to_frame": int|null},
#    "composition": {"preset", "anchor_u", "anchor_v",
#        "offset_u", "offset_v", "offset_x", "offset_y",
#        "headroom": {"mode","fraction"},
#        "lead_room": {"mode","fraction","direction"},
#        "safe_margin_x", "safe_margin_y", "strength"},
#    "smoothing": {"tau_seconds","dead_zone_w","dead_zone_h",
#        "damping","max_speed","max_accel","axes"},
#    "zoom": {"enabled","occupancy","padding","min_zoom","max_zoom",
#        "tau_seconds","dead_zone","max_rate","max_accel"},
#    "confidence": {"min"},
#    "loss": {"policy","hold_max_frames","reacquire_frames",
#        "min_valid_targets","revision_policy"},
#    "override": {"enabled","dx","dy","zoom_scale",
#                 "contribution_enabled"}}

SPEC_DEFAULTS: dict = {
    "version": SCHEMA_VERSION,
    "targets": [],
    "window": {"from_frame": None, "to_frame": None},
    "composition": {
        "preset": "center", "anchor_u": 0.5, "anchor_v": 0.5,
        "offset_u": 0.0, "offset_v": 0.0,
        "offset_x": 0.0, "offset_y": 0.0,
        "headroom": {"mode": "none", "fraction": 0.0},
        "lead_room": {"mode": "none", "fraction": 0.0,
                      "direction": None},
        "safe_margin_x": 0.0, "safe_margin_y": 0.0,
        "strength": 1.0},
    "smoothing": {"tau_seconds": 0.0,
                  "dead_zone_w": 0.0, "dead_zone_h": 0.0,
                  "damping": 0.0,
                  "max_speed": None, "max_accel": None,
                  "axes": "both"},
    "zoom": {"enabled": False, "occupancy": 0.6, "padding": 0.15,
             "min_zoom": None, "max_zoom": None,
             "tau_seconds": 0.0, "dead_zone": 0.0,
             "max_rate": None, "max_accel": None},
    "confidence": {"min": 0.0},
    "loss": {"policy": "hold_last", "hold_max_frames": None,
             "reacquire_frames": 0, "min_valid_targets": 1,
             "revision_policy": "report"},
    "override": {"enabled": False, "dx": 0.0, "dy": 0.0,
                 "zoom_scale": 1.0, "contribution_enabled": True},
}

_GROUP_FIELDS = {"headroom": ("mode", "fraction"),
                 "lead_room": ("mode", "fraction", "direction")}


def _group(state: dict, name: str) -> dict:
    v = state.get(name)
    if v is None:
        v = {}
    if not isinstance(v, dict):
        _fail(f"{name} must be an object")
    extra = set(v) - set(SPEC_DEFAULTS[name])
    if extra:
        _fail(f"{name}: unknown field(s) " + ", ".join(sorted(extra)))
    return v


def _sub(state: dict, parent: str, name: str) -> dict:
    v = state.get(name)
    if v is None:
        v = {}
    if not isinstance(v, dict):
        _fail(f"{parent}.{name} must be an object")
    extra = set(v) - set(_GROUP_FIELDS[name])
    if extra:
        _fail(f"{parent}.{name}: unknown field(s) "
              + ", ".join(sorted(extra)))
    return v


def _validate_targets(raw: Any) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        _fail("targets must be an array")
    if len(raw) > TRACK_MAX_TARGETS:
        _fail(f"at most {TRACK_MAX_TARGETS} tracking-camera targets")
    out: list[dict] = []
    seen: set[str] = set()
    for i, t in enumerate(raw):
        if not isinstance(t, dict):
            _fail(f"targets[{i}] must be an object")
        extra = set(t) - {"track_id", "clip_id", "weight", "priority",
                          "required", "anchor", "track_revision"}
        if extra:
            _fail(f"targets[{i}]: unknown field(s) "
                  + ", ".join(sorted(extra)))
        tid = _id_str(t.get("track_id"), f"targets[{i}].track_id")
        cid = t.get("clip_id")
        if cid is not None:
            cid = _id_str(cid, f"targets[{i}].clip_id")
        if tid in seen:
            _fail(f"targets[{i}]: duplicate track_id '{tid}'")
        seen.add(tid)
        anch = t.get("anchor")
        if anch is None:
            anch = {}
        if not isinstance(anch, dict):
            _fail(f"targets[{i}].anchor must be an object")
        extra = set(anch) - {"u", "v"}
        if extra:
            _fail(f"targets[{i}].anchor: unknown field(s) "
                  + ", ".join(sorted(extra)))
        pr = t.get("priority", 0)
        out.append({
            "track_id": tid, "clip_id": cid,
            "weight": _finite(t.get("weight", 1.0),
                              f"targets[{i}].weight", lo=1e-9, hi=1e6),
            "priority": _int(pr, f"targets[{i}].priority",
                             -(1 << 20), 1 << 20),
            "required": _bool(t.get("required", True),
                              f"targets[{i}].required"),
            "anchor": {
                "u": _finite(anch.get("u", 0.5),
                             f"targets[{i}].anchor.u", lo=0.0, hi=1.0),
                "v": _finite(anch.get("v", 0.5),
                             f"targets[{i}].anchor.v", lo=0.0, hi=1.0)},
            "track_revision": _opt_int(t.get("track_revision"),
                                       f"targets[{i}].track_revision",
                                       0, 1 << 40)})
    # Stable ordering: by declared priority then track_id — evaluation
    # order is canonical, never the caller's serialization order.
    out.sort(key=lambda t: (-t["priority"], t["track_id"]))
    return out


def validate_spec(state: Any) -> dict:
    """Structural + semantic validation of ``trackcamera/v1``.
    Returns the normalized spec; malformed/nonfinite/out-of-bounds or
    contradictory state is refused, never silently normalized."""
    if not isinstance(state, dict):
        _fail("tracking-camera spec must be an object")
    if state.get("version") != SCHEMA_VERSION:
        _fail(f"unsupported tracking-camera spec version "
              f"{state.get('version')!r}")
    extra = set(state) - set(SPEC_DEFAULTS)
    if extra:
        _fail("tracking-camera spec: unknown field(s) "
              + ", ".join(sorted(extra)))

    targets = _validate_targets(state.get("targets"))

    win = _group(state, "window")
    wf = _opt_int(win.get("from_frame"), "window.from_frame",
                  0, 1 << 40)
    wt = _opt_int(win.get("to_frame"), "window.to_frame", 0, 1 << 40)
    if wf is not None and wt is not None and wf > wt:
        _fail("window.from_frame must not exceed window.to_frame")
    window = {"from_frame": wf, "to_frame": wt}

    comp = _group(state, "composition")
    preset = _enum(comp.get("preset", "center"), "composition.preset",
                   COMPOSITION_PRESETS)
    anchor_u = _finite(comp.get("anchor_u", 0.5), "composition.anchor_u",
                       lo=0.0, hi=1.0)
    anchor_v = _finite(comp.get("anchor_v", 0.5), "composition.anchor_v",
                       lo=0.0, hi=1.0)
    hr = _sub(comp, "composition", "headroom")
    hr_mode = _enum(hr.get("mode", "none"),
                    "composition.headroom.mode", HEADROOM_MODES)
    hr_frac = _finite(hr.get("fraction", 0.0),
                      "composition.headroom.fraction", lo=0.0, hi=0.9)
    if hr_mode == "none" and hr_frac:
        _fail("composition.headroom.mode 'none' takes fraction 0")
    if hr_mode != "none" and hr_frac <= 0.0:
        _fail("composition.headroom requires fraction > 0")
    lr = _sub(comp, "composition", "lead_room")
    lr_mode = _enum(lr.get("mode", "none"),
                    "composition.lead_room.mode", LEAD_MODES)
    lr_frac = _finite(lr.get("fraction", 0.0),
                      "composition.lead_room.fraction", lo=0.0, hi=0.9)
    ldir = lr.get("direction")
    if ldir is not None:
        if not isinstance(ldir, (list, tuple)) or len(ldir) != 2:
            _fail("composition.lead_room.direction must be [dx, dy]")
        ldir = [_finite(ldir[0], "composition.lead_room.direction.dx",
                        lo=-1.0, hi=1.0),
                _finite(ldir[1], "composition.lead_room.direction.dy",
                        lo=-1.0, hi=1.0)]
        if ldir[0] == 0.0 and ldir[1] == 0.0:
            _fail("composition.lead_room.direction must be non-zero")
    if lr_mode == "none" and (lr_frac or ldir is not None):
        _fail("composition.lead_room.mode 'none' takes no fraction/"
              "direction")
    if lr_mode == "authored" and ldir is None:
        _fail("composition.lead_room.mode 'authored' requires an "
              "explicit direction")
    if lr_mode != "none" and lr_frac <= 0.0:
        _fail("composition.lead_room requires fraction > 0")
    smx = _finite(comp.get("safe_margin_x", 0.0),
                  "composition.safe_margin_x", lo=0.0,
                  hi=MAX_SAFE_MARGIN)
    smy = _finite(comp.get("safe_margin_y", 0.0),
                  "composition.safe_margin_y", lo=0.0,
                  hi=MAX_SAFE_MARGIN)
    composition = {
        "preset": preset, "anchor_u": anchor_u, "anchor_v": anchor_v,
        "offset_u": _finite(comp.get("offset_u", 0.0),
                            "composition.offset_u", lo=-1.0, hi=1.0),
        "offset_v": _finite(comp.get("offset_v", 0.0),
                            "composition.offset_v", lo=-1.0, hi=1.0),
        "offset_x": _finite(comp.get("offset_x", 0.0),
                            "composition.offset_x",
                            lo=-COORD_BOUND, hi=COORD_BOUND),
        "offset_y": _finite(comp.get("offset_y", 0.0),
                            "composition.offset_y",
                            lo=-COORD_BOUND, hi=COORD_BOUND),
        "headroom": {"mode": hr_mode, "fraction": hr_frac},
        "lead_room": {"mode": lr_mode, "fraction": lr_frac,
                      "direction": ldir},
        "safe_margin_x": smx, "safe_margin_y": smy,
        "strength": _finite(comp.get("strength", 1.0),
                            "composition.strength", lo=0.0, hi=1.0)}

    sm = _group(state, "smoothing")
    damping = _finite(sm.get("damping", 0.0), "smoothing.damping",
                      lo=0.0, hi=0.999)
    smoothing = {
        "tau_seconds": _finite(sm.get("tau_seconds", 0.0),
                               "smoothing.tau_seconds",
                               lo=0.0, hi=TAU_MAX_SECONDS),
        "dead_zone_w": _finite(sm.get("dead_zone_w", 0.0),
                               "smoothing.dead_zone_w", lo=0.0, hi=1.0),
        "dead_zone_h": _finite(sm.get("dead_zone_h", 0.0),
                               "smoothing.dead_zone_h", lo=0.0, hi=1.0),
        "damping": damping,
        "max_speed": _opt_f(sm.get("max_speed"), "smoothing.max_speed",
                            1e-6, MAX_SPEED),
        "max_accel": _opt_f(sm.get("max_accel"), "smoothing.max_accel",
                            1e-6, MAX_ACCEL),
        "axes": _enum(sm.get("axes", "both"), "smoothing.axes", AXES)}

    zm = _group(state, "zoom")
    zlo = _opt_f(zm.get("min_zoom"), "zoom.min_zoom", 1e-4, 1e4)
    zhi = _opt_f(zm.get("max_zoom"), "zoom.max_zoom", 1e-4, 1e4)
    if zlo is not None and zhi is not None and zlo > zhi:
        _fail("zoom.min_zoom must not exceed zoom.max_zoom")
    zoom = {
        "enabled": _bool(zm.get("enabled", False), "zoom.enabled"),
        "occupancy": _finite(zm.get("occupancy", 0.6), "zoom.occupancy",
                             lo=0.01, hi=1.0),
        "padding": _finite(zm.get("padding", 0.15), "zoom.padding",
                           lo=0.0, hi=10.0),
        "min_zoom": zlo, "max_zoom": zhi,
        "tau_seconds": _finite(zm.get("tau_seconds", 0.0),
                               "zoom.tau_seconds", lo=0.0,
                               hi=TAU_MAX_SECONDS),
        "dead_zone": _finite(zm.get("dead_zone", 0.0),
                             "zoom.dead_zone", lo=0.0, hi=1.0),
        "max_rate": _opt_f(zm.get("max_rate"), "zoom.max_rate",
                           1e-6, 1e4),
        "max_accel": _opt_f(zm.get("max_accel"), "zoom.max_accel",
                            1e-6, 1e6)}

    conf = _group(state, "confidence")
    confidence = {"min": _finite(conf.get("min", 0.0), "confidence.min",
                                 lo=0.0, hi=1.0)}

    ls = _group(state, "loss")
    policy = _enum(ls.get("policy", "hold_last"), "loss.policy",
                   LOSS_POLICIES)
    hold_max = _opt_int(ls.get("hold_max_frames"),
                        "loss.hold_max_frames", 1, MAX_HOLD_FRAMES)
    reacq = _int(ls.get("reacquire_frames", 0), "loss.reacquire_frames",
                 0, MAX_REACQUIRE_FRAMES)
    mvt = _int(ls.get("min_valid_targets", 1),
               "loss.min_valid_targets", 0, TRACK_MAX_TARGETS)
    rev_pol = _enum(ls.get("revision_policy", "report"),
                    "loss.revision_policy", REVISION_POLICIES)
    if policy == "hold_last" and hold_max == 0:
        _fail("loss.hold_max_frames must be positive or null")
    loss = {"policy": policy, "hold_max_frames": hold_max,
            "reacquire_frames": reacq, "min_valid_targets": mvt,
            "revision_policy": rev_pol}

    ov = _group(state, "override")
    override = {"enabled": _bool(ov.get("enabled", False),
                                 "override.enabled"),
                "dx": _finite(ov.get("dx", 0.0), "override.dx",
                              lo=-COORD_BOUND, hi=COORD_BOUND),
                "dy": _finite(ov.get("dy", 0.0), "override.dy",
                              lo=-COORD_BOUND, hi=COORD_BOUND),
                "zoom_scale": _finite(ov.get("zoom_scale", 1.0),
                                      "override.zoom_scale",
                                      lo=1e-4, hi=1e4),
                "contribution_enabled": _bool(
                    ov.get("contribution_enabled", True),
                    "override.contribution_enabled")}

    spec = {"version": SCHEMA_VERSION, "targets": targets,
            "window": window, "composition": composition,
            "smoothing": smoothing, "zoom": zoom,
            "confidence": confidence, "loss": loss,
            "override": override}
    if len(canonical_spec_json(spec).encode("utf-8")) \
            > TRACK_MAX_SPEC_BYTES:
        _fail(f"serialized spec exceeds {TRACK_MAX_SPEC_BYTES} bytes")
    return spec


def empty_spec() -> dict:
    return validate_spec({"version": SCHEMA_VERSION})


def canonical_spec_json(spec: dict) -> str:
    return A.canonical_json(spec)


def spec_bytes(spec: dict) -> int:
    return len(canonical_spec_json(spec).encode("utf-8"))


# ── evaluation ──────────────────────────────────────────────────────
#
# Injected authorities (identical on both mirrors — store + render):
#   resolve_obs(target, tl_frame) ->
#       {"x": f|None, "y": f|None,
#        "bounds": (x0,y0,x1,y1) | None,     # comp-space rect bounds
#        "valid": bool,                       # qualified observation
#        "state": "observed"|"corrected"|"interpolated"|"predicted"|
#                "rejected_confidence"|"lost"|"occluded"|"unavailable"|
#                "out_of_range"|"missing"|"stale",
#        "reason": str|None,
#        "confidence": f|None, "kind": str|None,
#        "src_frame": int|None}
#   eval_authored(tl_frame) -> the six authored camera params
#
# Both are pure functions of the timeline frame — the evaluator never
# touches persistence, clocks or mutable state itself.

ResolveObsFn = Callable[[dict, int], dict]
AuthoredFn = Callable[[int], dict[str, float]]

# Named composition anchors: normalized comp-space fractions (u →
# right, v → down, origin top-left) where the composite target point
# lands. group_center/safe share center geometry and differ in intent
# (safe pairs with the declared safe margins).
_PRESET_ANCHOR = {
    "center": (0.5, 0.5), "left_third": (1.0 / 3.0, 0.5),
    "right_third": (2.0 / 3.0, 0.5), "upper_third": (0.5, 1.0 / 3.0),
    "lower_third": (0.5, 2.0 / 3.0), "custom": (0.5, 0.5),
    "group_center": (0.5, 0.5), "safe": (0.5, 0.5)}


def _target_anchor_pt(x: float, y: float, bounds: tuple | None,
                      anchor: dict) -> tuple[float, float]:
    """A target's composite point: anchor fractions inside qualified
    bounds, else the resolved position (point observations — the
    anchor is inert there, never a fabricated bound)."""
    if bounds is None:
        return (x, y)
    return (bounds[0] + anchor["u"] * (bounds[2] - bounds[0]),
            bounds[1] + anchor["v"] * (bounds[3] - bounds[1]))


def _motion_direction(dseq: list, idx: int
                      ) -> tuple[float, float] | None:
    """Qualified motion direction at window index ``idx``: the unit
    vector of the most recent non-degenerate composite displacement.
    Returns None when no displacement can be qualified — the declared
    deterministic fallback then applies."""
    for k in range(idx - 1, -1, -1):
        a, b = dseq[k], dseq[k + 1]
        if a is None or b is None:
            continue
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = math.hypot(dx, dy)
        if n > ABS_TOL:
            return (dx / n, dy / n)
        return None
    return None


def eval_trackcamera(spec: dict, tl_frame: int, *,
                     resolve_obs: ResolveObsFn,
                     eval_authored: AuthoredFn,
                     comp_w: float, comp_h: float,
                     fps: float) -> dict:
    """The canonical tracking-camera evaluation at one timeline frame.

    ``tl_frame`` is an integer timeline frame; the caller maps the
    shot-local channel domain. Returns::

        {"status": "resolved"|"held"|"authored"|"unavailable"|
                   "refused"|"stale"|"out_of_scope",
         "offset": [ox, oy],            # contribution to cx/cy
                                        # (axis-masked, pre-override)
         "zoom": z | None,              # adaptive result else None
         "look_at": [x, y] | None,
         "params": {cx..anchor_y} | None,
         "targets": [{track_id, clip_id, weight, priority, required,
                      valid, state, reason, x, y, bounds,
                      contributes_region}],
         "flags": {"held": b, "reacquiring": b,
                   "authored_fallback": b,
                   "constrained": "none"|"constrained"|"unachievable",
                   "point_only": b, "stale": b},
         "diagnostics": {"window", "work", "truncated", "residual",
                         "notes": [...]}}

    A disabled/empty spec is refused upstream — this evaluates an
    ENABLED spec. ``override.contribution_enabled`` False keeps the
    override family while zeroing the tracking contribution (honest
    authored passthrough — manual camera corrections are never touched).
    """
    targets = spec["targets"]
    comp = spec["composition"]
    sm = spec["smoothing"]
    zm = spec["zoom"]
    conf_min = spec["confidence"]["min"]
    loss = spec["loss"]
    ov = spec["override"]
    win_decl = spec["window"]
    notes: list[str] = []
    work = 1

    # ── temporal applicability (declared, deterministic) ─────────
    wf, wt = win_decl["from_frame"], win_decl["to_frame"]
    if (wf is not None and tl_frame < wf) or (
            wt is not None and tl_frame > wt):
        return {"status": "out_of_scope",
                "reason": "timeline frame outside the binding's "
                          "declared window",
                "offset": [0.0, 0.0], "zoom": None, "look_at": None,
                "params": None, "targets": [],
                "flags": {"held": False, "reacquiring": False,
                          "authored_fallback": False,
                          "constrained": "none", "point_only": True,
                          "stale": False},
                "diagnostics": {"window": 0, "work": work,
                                "truncated": False, "residual": None,
                                "notes": notes}}

    # ── composition anchor (preset → normalized comp fractions) ──
    au, av = _PRESET_ANCHOR[comp["preset"]]
    if comp["preset"] == "custom":
        au, av = comp["anchor_u"], comp["anchor_v"]
    au = F._clamp(au + comp["offset_u"], 0.0, 1.0)
    av = F._clamp(av + comp["offset_v"], 0.0, 1.0)
    da = ((au - 0.5) * comp_w, (av - 0.5) * comp_h)

    n_targets = len(targets)
    # ── bounded reconstruction window ────────────────────────────
    # Stateful filters needing history: dead-zone gating, EMA, damping,
    # speed/accel clamps, contribution hold, reacquisition blending,
    # zoom smoothing/dead-zone/rate clamps.
    win_ema, alpha = F._ema_window(sm["tau_seconds"], fps)
    win_zema, zalpha = F._ema_window(
        zm["tau_seconds"] if zm["enabled"] else 0.0, fps)
    dz_active = sm["dead_zone_w"] > 0.0 or sm["dead_zone_h"] > 0.0
    holdable = loss["policy"] == "hold_last" and n_targets > 0
    window = 0
    if (dz_active or sm["damping"] > 0.0
            or sm["max_speed"] is not None or sm["max_accel"] is not None
            or loss["reacquire_frames"] > 0
            or (zm["enabled"] and (zm["dead_zone"] > 0.0
                                   or zm["max_rate"] is not None
                                   or zm["max_accel"] is not None))):
        window = HISTORY_MAX_FRAMES
    window = max(window, win_ema, win_zema)
    if holdable:
        # hold still needs a bounded look-back — never unbounded: an
        # unbounded hold replays full history; a declared hold bound
        # caps the look-back at hold_max_frames + 1 (frames older than
        # the bound can never feed the hold — evaluating them is dead
        # work against the aggregate budget).
        window = max(
            window,
            HISTORY_MAX_FRAMES if loss["hold_max_frames"] is None
            else min(loss["hold_max_frames"] + 1, HISTORY_MAX_FRAMES))
    per_frame = max(1, n_targets + 1)
    max_window = TRACK_EVAL_LIMIT // per_frame
    truncated = window > max_window
    window = min(window, max_window)
    work = (window + 1) * per_frame
    residual = None
    if sm["tau_seconds"] > 0:
        residual = (1.0 - alpha) ** (win_ema if not truncated else window)
        if truncated:
            notes.append("history window truncated by the work bound "
                         f"— EMA residual ≤ {residual:.3g} of target "
                         "range")

    t0 = tl_frame - window
    hold_limit = loss["hold_max_frames"]

    # ── per-frame target resolution over the window ──────────────
    # For each frame: per-target validity → weighted centroid T(i) +
    # group region bounds → composite D_raw via the follow formula
    # (anchor + authored affine). Missing targets never fabricate.
    dseq: list[tuple[float, float] | None] = []
    bseq: list[tuple | None] = []          # qualified group region bounds
    rseq: list[list[tuple[float, float]] | None] = []  # obs corner pts
    per_target_last: list[dict] = []
    missing_req: list[str] = []
    point_only = True
    any_stale = False

    for i in range(t0, tl_frame + 1):
        pts: list[tuple[float, float]] = []
        wts: list[float] = []
        bx0 = by0 = bx1 = by1 = None
        valid_here = 0
        missing_required: list[str] = []
        rejected: list[str] = []
        if i == tl_frame:
            per_target_last = []
        for trg in targets:
            r = resolve_obs(trg, i)
            if i == tl_frame:
                per_target_last.append({
                    "track_id": trg["track_id"],
                    "clip_id": trg["clip_id"],
                    "weight": trg["weight"], "priority": trg["priority"],
                    "required": trg["required"],
                    "valid": bool(r.get("valid")),
                    "state": r.get("state"),
                    "reason": r.get("reason"),
                    "confidence": r.get("confidence"),
                    "kind": r.get("kind"),
                    "src_frame": r.get("src_frame"),
                    "x": r.get("x"), "y": r.get("y"),
                    "bounds": r.get("bounds"),
                    "contributes_region": bool(
                        r.get("valid") and r.get("bounds"))})
                if r.get("state") == "stale":
                    any_stale = True
            if r.get("state") == "stale":
                any_stale = True
            if not r.get("valid"):
                if r.get("state") == "rejected_confidence":
                    rejected.append(trg["track_id"])
                if trg["required"]:
                    missing_required.append(trg["track_id"])
                continue
            valid_here += 1
            b = r.get("bounds")
            pts.append(_target_anchor_pt(r["x"], r["y"], b,
                                         trg["anchor"]))
            wts.append(trg["weight"])
            if b is not None:
                point_only = False
                bx0 = b[0] if bx0 is None else min(bx0, b[0])
                by0 = b[1] if by0 is None else min(by0, b[1])
                bx1 = b[2] if bx1 is None else max(bx1, b[2])
                by1 = b[3] if by1 is None else max(by1, b[3])
        if rejected and i == tl_frame:
            notes.append("observation(s) rejected by the confidence "
                         "policy: " + ", ".join(sorted(set(rejected))))
        frame_valid = (
            valid_here >= loss["min_valid_targets"]
            and not missing_required and valid_here > 0)
        if not frame_valid:
            dseq.append(None)
            bseq.append(None)
            rseq.append(None)
            missing_req.extend(missing_required)
            continue
        sw = sum(wts)
        tx = sum(p[0] * w for p, w in zip(pts, wts)) / sw
        ty = sum(p[1] * w for p, w in zip(pts, wts)) / sw
        a = eval_authored(i)
        ax_, ay_ = a["anchor_x"], a["anchor_y"]
        z_i = a["zoom"]
        th = math.radians(a["rotation_deg"])
        ct, st_ = math.cos(th), math.sin(th)
        # L = T − a + R(θ)(a − Δa/z) — the same look-at formula the
        # Wave 3 follow derives (screen(T) = C + Δa under the authored
        # affine, pivot included).
        gx = ax_ - da[0] / z_i
        gy = ay_ - da[1] / z_i
        dx = tx - ax_ + (ct * gx - st_ * gy)
        dy = ty - ay_ + (st_ * gx + ct * gy)
        dseq.append((dx, dy))
        bseq.append((bx0, by0, bx1, by1) if bx0 is not None else None)
        # (reacquisition blending runs as a post-pass over the held
        # flags — see "deterministic reacquisition blend" below)

    if missing_req:
        notes.append("required target(s) missing inside the window: "
                     + ", ".join(sorted(set(missing_req))))
    if zm["enabled"] and point_only:
        notes.append("adaptive zoom inert — targets carry no "
                     "authoritative bounds (point-only observations; "
                     "no full-body containment claim)")

    # ── per-frame composite status → D_raw sequence ──────────────
    # Invalid frames resolve through the declared loss policy:
    #   hold_last → last valid contribution held (bounded)
    #   authored  → contribution zeroed (authored passthrough)
    #   refuse    → typed refusal at the evaluated frame
    held_flags = [False] * (window + 1)
    authored_flags = [False] * (window + 1)
    refused_frame = False
    seen_d: tuple[float, float] | None = None
    seen_frame: int | None = None
    for k, d in enumerate(dseq):
        i = t0 + k
        if d is not None:
            # the most recent VALID contribution at this frame — a
            # hold never reaches forward in time (no future leak).
            seen_d, seen_frame = d, i
            continue
        if loss["policy"] == "hold_last" and seen_d is not None:
            if hold_limit is None or (i - seen_frame <= hold_limit):
                dseq[k] = seen_d
                bseq[k] = None
                held_flags[k] = True
                continue
        elif loss["policy"] == "authored":
            authored_flags[k] = True
            continue
        elif loss["policy"] == "refuse" and i == tl_frame:
            refused_frame = True

    # Strict revision policy: a stale pin at the evaluated frame is a
    # typed refusal, never silently ignored or silently upgraded.
    if any_stale and loss["revision_policy"] == "strict":
        return {"status": "stale",
                "reason": "a bound track's revision changed after "
                          "binding — re-pin or relax "
                          "loss.revision_policy",
                "offset": [0.0, 0.0], "zoom": None, "look_at": None,
                "params": None, "targets": per_target_last,
                "flags": {"held": False, "reacquiring": False,
                          "authored_fallback": False,
                          "constrained": "none",
                          "point_only": point_only, "stale": True},
                "diagnostics": {"window": window, "work": work,
                                "truncated": truncated,
                                "residual": residual, "notes": notes}}
    if any_stale:
        notes.append("a bound track's revision changed after binding "
                     "(report policy — evaluation continues on the "
                     "current authoritative rows)")

    if refused_frame:
        return {"status": "refused",
                "reason": "a required tracking target does not "
                          "resolve at this frame — loss.policy is "
                          "'refuse'",
                "offset": [0.0, 0.0], "zoom": None, "look_at": None,
                "params": None, "targets": per_target_last,
                "flags": {"held": False, "reacquiring": False,
                          "authored_fallback": False,
                          "constrained": "none",
                          "point_only": point_only, "stale": any_stale},
                "diagnostics": {"window": window, "work": work,
                                "truncated": truncated,
                                "residual": residual, "notes": notes}}

    if dseq[window] is None:
        # No contribution this frame: authored fallback when declared,
        # otherwise an honest unavailable answer.
        st = "authored" if (loss["policy"] == "authored"
                            or not targets) else "unavailable"
        return {"status": st,
                "offset": [0.0, 0.0], "zoom": None, "look_at": None,
                "params": None, "targets": per_target_last,
                "flags": {"held": False, "reacquiring": False,
                          "authored_fallback": st == "authored",
                          "constrained": "none",
                          "point_only": point_only, "stale": any_stale},
                "diagnostics": {"window": window, "work": work,
                                "truncated": truncated,
                                "residual": residual, "notes": notes}}

    # ── deterministic reacquisition blend ────────────────────────
    # A contribution resuming after ≥1 invalid frame blends from the
    # held point to the resolved point over reacquire_frames (linear —
    # bounded, declared, never a snap). Blend runs BEFORE temporal
    # filters so motion constraints still apply to the transition.
    reacquiring = False
    R = loss["reacquire_frames"]
    if R > 0:
        prev_valid: tuple[float, float] | None = None
        gap_run = 0
        for k, d in enumerate(dseq):
            if held_flags[k]:
                gap_run += 1
                continue
            if d is None:
                continue
            if gap_run > 0 and prev_valid is not None:
                steps = k - (k - gap_run)  # frames since resume start
                for j in range(k - gap_run + 1, k + 1):
                    dj = dseq[j]
                    if dj is None:
                        break
                    steps = j - (k - gap_run)
                    t_ = min(1.0, steps / R)
                    dseq[j] = (prev_valid[0] + (dj[0] - prev_valid[0])
                               * t_,
                               prev_valid[1] + (dj[1] - prev_valid[1])
                               * t_)
                    if j == window:
                        reacquiring = t_ < 1.0
                gap_run = 0
            prev_valid = dseq[k]

    # ── temporal filters on the D_raw sequence ───────────────────
    dfilt: list[tuple[float, float] | None] = list(dseq)
    if dz_active:  # dead-zone gating — same latch as camerafollow
        hw = sm["dead_zone_w"] * comp_w / 2.0
        hh = sm["dead_zone_h"] * comp_h / 2.0
        cur: tuple[float, float] | None = None
        for k, d in enumerate(dfilt):
            if d is None:
                continue
            if cur is None:
                cur = d
                continue
            zx0, zy0 = cur[0] - hw, cur[1] - hh
            zx1, zy1 = cur[0] + hw, cur[1] + hh
            if zx0 <= d[0] <= zx1 and zy0 <= d[1] <= zy1:
                dfilt[k] = cur
                continue
            cx_ = F._clamp(d[0], zx0, zx1)
            cy_ = F._clamp(d[1], zy0, zy1)
            cur = (d[0] + cur[0] - cx_, d[1] + cur[1] - cy_)
            dfilt[k] = cur
    if sm["tau_seconds"] > 0.0:  # EMA — Wave 3 semantics verbatim
        cur2: tuple[float, float] | None = None
        for k, d in enumerate(dfilt):
            if d is None:
                continue
            cur2 = d if cur2 is None else (
                cur2[0] + alpha * (d[0] - cur2[0]),
                cur2[1] + alpha * (d[1] - cur2[1]))
            dfilt[k] = cur2
    if sm["damping"] > 0.0:
        # First-order damping — a per-frame approach coefficient on the
        # residual: D_i = D_{i−1} + (1−damping)·(raw_i − D_{i−1}).
        keep = 1.0 - sm["damping"]
        curd: tuple[float, float] | None = None
        for k, d in enumerate(dfilt):
            if d is None:
                continue
            curd = d if curd is None else (
                curd[0] + keep * (d[0] - curd[0]),
                curd[1] + keep * (d[1] - curd[1]))
            dfilt[k] = curd
    # Translational motion constraints (velocity → acceleration clamps,
    # applied in that order — a speed-limited frame is then accel-
    # limited). Vector-norm clamps; deterministic over the window.
    if sm["max_speed"] is not None or sm["max_accel"] is not None:
        vmax = (sm["max_speed"] / fps) if sm["max_speed"] is not None \
            else None
        amax = ((sm["max_accel"] / (fps * fps))
                if sm["max_accel"] is not None else None)
        prev_d: tuple[float, float] | None = None
        prev_v: tuple[float, float] = (0.0, 0.0)
        for k, d in enumerate(dfilt):
            if d is None:
                continue
            if prev_d is None:
                prev_d = d
                prev_v = (0.0, 0.0)
                continue
            vx, vy = d[0] - prev_d[0], d[1] - prev_d[1]
            if vmax is not None:
                nv = math.hypot(vx, vy)
                if nv > vmax and nv > 0:
                    vx, vy = vx * vmax / nv, vy * vmax / nv
            if amax is not None:
                ax_, ay_ = vx - prev_v[0], vy - prev_v[1]
                na = math.hypot(ax_, ay_)
                if na > amax and na > 0:
                    vx, vy = (prev_v[0] + ax_ * amax / na,
                              prev_v[1] + ay_ * amax / na)
            d2 = (prev_d[0] + vx, prev_d[1] + vy)
            dfilt[k] = d2
            prev_d, prev_v = d2, (vx, vy)
    D = dfilt[window]
    assert D is not None

    # ── composition adjustments on the achieved anchor ────────────
    # Headroom (region-qualified or authored-anchor only — never an
    # inferred body part): shift the look-at UP so the target gains
    # fraction·(region height) of space above its anchor point.
    constrained = "none"
    group_b = bseq[window]
    hr = comp["headroom"]
    if hr["mode"] != "none" and hr["fraction"] > 0.0:
        if group_b is not None:
            rh = group_b[3] - group_b[1]
            D = (D[0], D[1] + hr["fraction"] * rh)
        elif hr["mode"] == "fraction":
            notes.append("headroom inert — no qualified region "
                         "geometry (point observations carry no "
                         "authored height)")
    # Lead room (qualified motion direction or authored direction):
    # shift the look-at ALONG the direction by fraction·comp diag so
    # the target gains space ahead of its motion.
    lr = comp["lead_room"]
    if lr["mode"] != "none" and lr["fraction"] > 0.0:
        if lr["mode"] == "authored":
            ldir = lr["direction"]
            ln = math.hypot(ldir[0], ldir[1])
            ldir = (ldir[0] / ln, ldir[1] / ln)
        else:
            ldir = _motion_direction(dseq, window)
        if ldir is None:
            notes.append("lead room fallback — no qualified motion "
                         "direction (declared fallback: no lead "
                         "applied)")
        else:
            diag = math.hypot(comp_w, comp_h)
            D = (D[0] + ldir[0] * lr["fraction"] * diag,
                 D[1] + ldir[1] * lr["fraction"] * diag)
    # Safe margins: the composite bounds must remain inside the safe
    # rect (margin fractions of comp dims). Constrain the look-at the
    # minimum amount to re-contain; when the region itself exceeds the
    # safe rect the composition is honestly UNACHIEVABLE — disclosed,
    # never silently satisfied.
    smx, smy = comp["safe_margin_x"], comp["safe_margin_y"]
    if (smx or smy) and group_b is not None:
        sx0, sy0 = smx * comp_w, smy * comp_h
        sx1, sy1 = comp_w - sx0, comp_h - sy0
        # the bounds move with the achieved look-at: current anchor
        # places the centroid at (au·W, av·H); bounds shift by the
        # same delta the centroid moved.
        mx = au * comp_w - (group_b[0] + group_b[2]) / 2.0 + \
            (D[0] - au * comp_w)
        my = av * comp_h - (group_b[1] + group_b[3]) / 2.0 + \
            (D[1] - av * comp_h)
        gb = (group_b[0] + mx, group_b[1] + my,
              group_b[2] + mx, group_b[3] + my)
        if gb[2] - gb[0] > sx1 - sx0 or gb[3] - gb[1] > sy1 - sy0:
            constrained = "unachievable"
            notes.append("safe-margin composition unachievable — "
                         "qualified group bounds exceed the safe "
                         "rect; constraints not simultaneously "
                         "satisfiable")
        else:
            ddx = (max(sx0 - gb[0], 0.0) - max(gb[2] - sx1, 0.0))
            ddy = (max(sy0 - gb[1], 0.0) - max(gb[3] - sy1, 0.0))
            if ddx or ddy:
                D = (D[0] + ddx, D[1] + ddy)
                constrained = "constrained"
                notes.append("safe-margin constraint applied — the "
                             "requested composition was adjusted "
                             "minimally to keep the group inside the "
                             "safe rect")
    elif (smx or smy) and group_b is None:
        notes.append("safe margins inert — no qualified region "
                     "geometry to constrain (point observations are "
                     "position constraints only)")

    # ── adaptive zoom (qualified region bounds only) ──────────────
    z_follow: float | None = None
    if zm["enabled"]:
        zseq: list[float | None] = []
        for k, b in enumerate(bseq):
            if b is None or dseq[k] is None:
                zseq.append(None)
                continue
            bw = (b[2] - b[0]) * (1.0 + zm["padding"])
            bh = (b[3] - b[1]) * (1.0 + zm["padding"])
            # occupancy = qualified region extent as a fraction of the
            # comp dims → the zoom that places it there.
            z_raw = min(comp_w * zm["occupancy"] / bw if bw > 0 else 1e4,
                        comp_h * zm["occupancy"] / bh if bh > 0 else 1e4)
            z_lo = zm["min_zoom"] if zm["min_zoom"] is not None else 1e-4
            z_hi = zm["max_zoom"] if zm["max_zoom"] is not None else 1e4
            zseq.append(F._clamp(z_raw, z_lo, z_hi))
        if not point_only:
            zcur: float | None = None
            for k, zv in enumerate(zseq):
                if zv is None:
                    continue
                if zcur is None:
                    zcur = zv
                    continue
                if zm["dead_zone"] > 0.0 and \
                        abs(zv - zcur) / max(zcur, 1e-9) \
                        <= zm["dead_zone"]:
                    continue  # inside the zoom dead zone → hold
                nv = zcur + zalpha * (zv - zcur) \
                    if zm["tau_seconds"] > 0 else zv
                if zm["max_rate"] is not None:
                    step = zm["max_rate"] / fps
                    nv = zcur + F._clamp(nv - zcur, -step, step)
                zcur = nv
            z_follow = zcur

    # ── framing offset + composition (order 5 + 6) ───────────────
    D = (D[0] + comp["offset_x"], D[1] + comp["offset_y"])
    a_t = eval_authored(tl_frame)
    strength = comp["strength"]
    ox = (D[0] - comp_w / 2.0) * strength
    oy = (D[1] - comp_h / 2.0) * strength
    if sm["axes"] == "x":
        oy = 0.0
    elif sm["axes"] == "y":
        ox = 0.0
    if not ov["contribution_enabled"]:
        ox = oy = 0.0
        notes.append("tracking contribution disabled by override — "
                     "authored camera stands (contribution_enabled "
                     "is False)")
    held_now = held_flags[window]
    authored_now = authored_flags[window]
    if held_now:
        notes.append("camera contribution held — last valid "
                     "qualified contribution within the bounded "
                     "window")
    if authored_now:
        notes.append("authored fallback active — the tracking "
                     "contribution is zero this frame")
    if reacquiring:
        notes.append("reacquisition transition active — held "
                     "contribution blending to the resolved position "
                     "over loss.reacquire_frames")
    cx = ox + a_t["cx"] + (ov["dx"] if ov["enabled"] else 0.0)
    cy = oy + a_t["cy"] + (ov["dy"] if ov["enabled"] else 0.0)
    zs = ov["zoom_scale"] if ov["enabled"] else 1.0
    zoom = (z_follow if z_follow is not None else a_t["zoom"]) * zs
    params = {"cx": cx, "cy": cy, "zoom": zoom,
              "rotation_deg": a_t["rotation_deg"],
              "anchor_x": a_t["anchor_x"], "anchor_y": a_t["anchor_y"]}
    status = "held" if held_now else (
        "authored" if authored_now else "resolved")
    return {"status": status,
            "offset": [ox, oy], "zoom": z_follow,
            "look_at": [D[0], D[1]],
            "params": params, "targets": per_target_last,
            "flags": {"held": held_now, "reacquiring": reacquiring,
                      "authored_fallback": authored_now,
                      "constrained": constrained,
                      "point_only": point_only, "stale": any_stale},
            "diagnostics": {"window": window, "work": work,
                            "truncated": truncated,
                            "residual": residual, "notes": notes}}


# ── observation eligibility (shared by both resolver mirrors) ───────

def observation_state(obs: dict | None, *, conf_min: float,
                      pinned_revision: int | None,
                      current_revision: int | None) -> dict:
    """Classify one evaluated observation against the binding's
    eligibility policy — the SAME state vocabulary on the store and
    render mirrors so evaluation sees identical answers:

        {"valid": bool, "state": str, "confidence": f|None,
         "kind": str|None}

    Eligible kinds are measurements or policy-derived rows
    (observed/corrected/interpolated/predicted) that are visible and
    pass the confidence gate (a NULL confidence is honest data —
    it passes like the maskbind rule). Lost/occluded/unavailable rows
    never contribute a position.
    """
    if obs is None:
        return {"valid": False, "state": "missing",
                "confidence": None, "kind": None}
    kind = obs.get("kind")
    if kind not in ELIGIBLE_KINDS:
        return {"valid": False, "state": kind or "unavailable",
                "confidence": obs.get("confidence"), "kind": kind}
    if not obs.get("visible", True):
        return {"valid": False, "state": "occluded",
                "confidence": obs.get("confidence"), "kind": kind}
    conf = obs.get("confidence")
    if conf is not None and conf < conf_min:
        return {"valid": False, "state": "rejected_confidence",
                "confidence": conf, "kind": kind}
    if (pinned_revision is not None and current_revision is not None
            and pinned_revision != current_revision):
        return {"valid": True, "state": "stale",
                "confidence": conf, "kind": kind}
    return {"valid": True, "state": kind,
            "confidence": conf, "kind": kind}
