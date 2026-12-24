"""AVEP-1 — foundational animation contracts and deterministic evaluation.

IA-R01 time domains: every animation :class:`Channel` declares exactly
one ``time_domain``; a channel's keyframes live in that domain and never
mix with another. ``clip_local`` (default) counts integer frames from
the clip's timeline start — the animation origin is STABLE (IA-R02):
moving, rippling or re-tracking a clip never rewrites its keyframes;
only an explicit trim/split lifecycle operation changes the active
interval, and it never changes stored keyframes. ``source_content``
counts SOURCE frames for content-linked animation. ``composition`` and
``normalized`` are representation-reserved: the schema admits them but
no increment-1 operation produces them.

Transform: one canonical affine mapping — column-vector convention,

    M = T(pos) · T(anchor) · R(rot) · S(scale) · T(−anchor)

applied to the clip's FITTED rect inside the composition canvas and
composed with the existing base placement (fit-scale + centered
overlay). ``pos`` is a composition-space translation in pixels on top of
the existing placement, so the neutral parameter set is the identity
mapping — a clip that was never animated emits byte-identical export
argv to the pre-AVEP pipeline (IA-R04).

Evaluation is deterministic (IA-R05): discrete state (identifiers,
integer frames, time domains, interpolation modes, validation outcomes,
canonical serialized state) compares EXACTLY; continuous values use the
canonical operation ordering documented below and compare within
abs 1e-6 / rel 1e-9 against the TypeScript mirror
(apps/desktop/src/features/workspace/anim/animEval.ts) via the shared
conformance vectors (backend/tests/data/anim_conformance_vectors.json).
Bitwise float equality across languages is NOT required.

Lifecycle (IA-R03): all stored keyframes survive trim and split, so the
retained interval evaluates identically to the original (the keys that
shape a boundary-crossing segment are never deleted). Boundary
keyframes are inserted so each retained interval is self-describing;
future curve types may additionally carry segment metadata in the
reserved ``curve`` field instead of relying on boundary keys alone.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Any

TIME_DOMAINS = ("clip_local", "source_content", "composition", "normalized")
INTERP_MODES = ("hold", "linear", "ease_in_out")

ABS_TOL = 1e-6
REL_TOL = 1e-9


class AnimError(ValueError):
    """Deterministic animation-contract violation — maps to UCC 422."""


def _fail(msg: str) -> None:
    raise AnimError(msg)


# ── Canonical parameter registry (IA-R04) ────────────────────────────


@dataclass(frozen=True)
class ParamSpec:
    """One canonical clip-level animation/transform parameter."""
    name: str
    default: float
    minimum: float | None = None
    maximum: float | None = None
    animatable: bool = True


PARAMS: dict[str, ParamSpec] = {p.name: p for p in (
    # Composition-space offset ON TOP of the existing centered fit
    # placement — pixels, origin top-left, +x right, +y down.
    ParamSpec("pos_x", 0.0),
    ParamSpec("pos_y", 0.0),
    # Unitless multipliers of the fitted rect; negative = reflection.
    ParamSpec("scale_x", 1.0, -1e4, 1e4),
    ParamSpec("scale_y", 1.0, -1e4, 1e4),
    # Degrees, clockwise-positive under the top-left/y-down frame.
    # Unbounded on purpose: multi-rotation animation is representable.
    ParamSpec("rotation_deg", 0.0),
    # Normalized [0,1] within the FITTED rect (0.5/0.5 = center).
    ParamSpec("anchor_x", 0.5, 0.0, 1.0),
    ParamSpec("anchor_y", 0.5, 0.0, 1.0),
    ParamSpec("opacity", 1.0, 0.0, 1.0),
)}
SCALE_LINKED_DEFAULT = True

NEUTRAL: dict[str, float] = {n: p.default for n, p in PARAMS.items()}


def _finite_number(v: Any, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        _fail(f"{name}: expected a number, got {type(v).__name__}")
    f = float(v)
    if not math.isfinite(f):
        _fail(f"{name}: value must be finite")
    return f


def validate_params(params: dict) -> dict[str, float]:
    """Validate + normalize a transform-parameter mapping.

    Unknown keys, non-finite numbers, bools and range violations are
    hard failures — the contract never silently clamps.
    """
    if not isinstance(params, dict):
        _fail("transform params must be an object")
    out: dict[str, float] = {}
    for k, v in params.items():
        spec = PARAMS.get(k)
        if spec is None:
            _fail(f"unknown parameter '{k}'")
        f = _finite_number(v, k)
        if spec.minimum is not None and f < spec.minimum:
            _fail(f"{k}: {f} below minimum {spec.minimum}")
        if spec.maximum is not None and f > spec.maximum:
            _fail(f"{k}: {f} above maximum {spec.maximum}")
        out[k] = f
    return out


def resolved_params(params: dict | None) -> dict[str, float]:
    """Full parameter set = validated overrides on NEUTRAL defaults."""
    merged = dict(NEUTRAL)
    merged.update(validate_params(params or {}))
    return merged


def is_neutral(params: dict) -> bool:
    """True when params reproduce the identity (no-op) transform."""
    try:
        p = resolved_params(params)
    except AnimError:
        return False
    return all(p[k] == NEUTRAL[k] for k in NEUTRAL)


# ── Canonical affine matrix — (a,b,c,d,e,f) for [[a,c,e],[b,d,f],[0,0,1]] ──

Matrix = tuple[float, float, float, float, float, float]

IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_mul(m1: Matrix, m2: Matrix) -> Matrix:
    """m1·m2 — apply m2 first, then m1 (column-vector convention)."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)


def _translate(tx: float, ty: float) -> Matrix:
    return (1.0, 0.0, 0.0, 1.0, tx, ty)


def _rotate(deg: float) -> Matrix:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return (c, s, -s, c, 0.0, 0.0)


def _scale(sx: float, sy: float) -> Matrix:
    return (sx, 0.0, 0.0, sy, 0.0, 0.0)


def transform_matrix(params: dict, fitted_w: float, fitted_h: float) -> Matrix:
    """M = T(pos)·T(anchor)·R·S·T(−anchor) over the fitted rect.

    ``fitted_w/fitted_h`` are the rect dimensions produced by the
    existing fit-scale stage; the matrix maps that rect's local coords
    (origin at its top-left) into composition-canvas coords. Canonical
    operation ordering is exactly the left-to-right fold below — the
    TypeScript mirror must reproduce this ordering, not merely the
    algebraic result.
    """
    p = resolved_params(params)
    ax = p["anchor_x"] * fitted_w
    ay = p["anchor_y"] * fitted_h
    m = mat_mul(_translate(p["pos_x"] + ax, p["pos_y"] + ay),
                _rotate(p["rotation_deg"]))
    m = mat_mul(m, _scale(p["scale_x"], p["scale_y"]))
    return mat_mul(m, _translate(-ax, -ay))


def apply_matrix(m: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


# ── Channels and keyframes (IA-R01/02) ───────────────────────────────


@dataclass(frozen=True)
class Keyframe:
    """One keyframe. ``interp`` describes the segment LEAVING this key
    (key → next key); the last key's interp is inert metadata.
    ``id`` is the stable persistent identity assigned by the
    persistence increment (I2) — the pure contract layer treats it as
    an opaque pass-through string like the channel ``id``."""
    frame: int
    value: float
    interp: str = "linear"
    curve: dict | None = None  # reserved — future bezier/ease metadata
    id: str | None = None


@dataclass(frozen=True)
class Channel:
    """One animated parameter on one clip — owns the time domain.

    ``keys`` are sorted by frame with unique frames; ``static_value``
    is used whenever the channel is disabled or empty (``None`` falls
    back to the parameter default). ``id``/``key ids`` belong to the
    persistence increment — the pure contract layer treats them as
    opaque pass-through strings.
    """
    param: str
    time_domain: str = "clip_local"
    enabled: bool = True
    keys: tuple[Keyframe, ...] = ()
    static_value: float | None = None
    id: str | None = None

    def __post_init__(self) -> None:
        if self.param not in PARAMS:
            _fail(f"channel on unknown parameter '{self.param}'")
        if self.time_domain not in TIME_DOMAINS:
            _fail(f"unknown time_domain '{self.time_domain}'")
        if self.static_value is not None:
            spec = PARAMS[self.param]
            f = _finite_number(self.static_value, self.param)
            if spec.minimum is not None and f < spec.minimum:
                _fail(f"{self.param}: static value below minimum")
            if spec.maximum is not None and f > spec.maximum:
                _fail(f"{self.param}: static value above maximum")
        prev = -1
        for k in self.keys:
            if isinstance(k.frame, bool) or not isinstance(k.frame, int):
                _fail("keyframe frame must be an integer")
            if k.frame < 0:
                _fail("keyframe frame must be >= 0")
            if k.frame <= prev:
                _fail("keyframe frames must be strictly increasing "
                      "(duplicate frames are rejected)")
            prev = k.frame
            if k.interp not in INTERP_MODES:
                _fail(f"unknown interp '{k.interp}'")
            spec = PARAMS[self.param]
            f = _finite_number(k.value, self.param)
            if spec.minimum is not None and f < spec.minimum:
                _fail(f"{self.param}: keyframe value below minimum")
            if spec.maximum is not None and f > spec.maximum:
                _fail(f"{self.param}: keyframe value above maximum")


def make_channel(param: str, keys: list[Keyframe] | tuple[Keyframe, ...],
                 **kw) -> Channel:
    """Build a validated channel — sorts keys, rejects duplicates."""
    return Channel(param=param, keys=tuple(sorted(
        keys, key=lambda k: k.frame)), **kw)


def _static(channel: Channel) -> float:
    return (PARAMS[channel.param].default if channel.static_value is None
            else channel.static_value)


def evaluate(channel: Channel, frame: int) -> float:
    """Deterministic value of ``channel`` at integer ``frame``.

    Disabled or empty channel → static value. Frame before the first
    key → first key's value; after the last → last key's value; exactly
    on a key → that key's value. Otherwise the leaving key's ``interp``
    selects the segment rule: ``hold`` keeps the left value; ``linear``
    interpolates positionally; ``ease_in_out`` applies the cubic
    smoothstep 3t²−2t³ over the segment.
    """
    if isinstance(frame, bool) or not isinstance(frame, int):
        _fail("evaluate: frame must be an integer")
    if not channel.enabled or not channel.keys:
        return _static(channel)
    keys = channel.keys
    if frame <= keys[0].frame:
        return keys[0].value
    if frame >= keys[-1].frame:
        return keys[-1].value
    hi = 1
    while keys[hi].frame <= frame:
        hi += 1
    lo = keys[hi - 1]
    if lo.interp == "hold":
        return lo.value
    t = (frame - lo.frame) / (keys[hi].frame - lo.frame)
    if lo.interp == "ease_in_out":
        t = t * t * (3.0 - 2.0 * t)
    return lo.value + t * (keys[hi].value - lo.value)


def evaluate_transform(channels: dict[str, Channel], frame: int) -> dict[str, float]:
    """All params at ``frame`` — channelled params evaluated, rest neutral."""
    out = dict(NEUTRAL)
    for name, ch in channels.items():
        if name not in PARAMS:
            _fail(f"channel on unknown parameter '{name}'")
        out[name] = evaluate(ch, frame)
    return out


# ── Time-domain mapping (IA-R01) — exact rational math ───────────────


def convert_frame(n: int, src: str, dst: str, *,
                  tl_fps: Fraction, src_fps: Fraction,
                  position: int, in_frame: int, tl_frames: int) -> Fraction:
    """Convert a frame coordinate between time domains via clip_local.

    ``tl_fps``/``src_fps`` are exact rationals (timeline and source
    rates). ``position`` is the clip's timeline start (timeline frames),
    ``in_frame`` its source in-point, ``tl_frames`` its timeline extent.
    Conversion to/from ``composition``/``normalized`` is exact
    Fraction arithmetic — callers quantize only at a render boundary.
    """
    if src not in TIME_DOMAINS or dst not in TIME_DOMAINS:
        _fail(f"unknown time domain {src!r} or {dst!r}")
    if isinstance(n, bool) or not isinstance(n, int):
        _fail("convert_frame: n must be an integer frame")
    if tl_fps <= 0 or src_fps <= 0:
        _fail("fps values must be positive")
    # src → clip_local (rational where domains are non-integer aligned)
    if src == "clip_local":
        cl = Fraction(n)
    elif src == "source_content":
        cl = Fraction(n - in_frame) * tl_fps / src_fps
    elif src == "composition":
        cl = Fraction(n - position)
    else:  # normalized ∈ [0,1] — n is the numerator over tl_frames
        cl = Fraction(n)  # callers pass integer frame; normalized keys
        # are future-reserved — treat n as clip-local for now
    # clip_local → dst
    if dst == "clip_local":
        return cl
    if dst == "source_content":
        return Fraction(in_frame) + cl * src_fps / tl_fps
    if dst == "composition":
        return Fraction(position) + cl
    return cl / Fraction(tl_frames)


# ── Lifecycle (IA-R03) — non-destructive, continuity-preserving ──────


def _segment_interp(channel: Channel, frame: int) -> str:
    """Interp mode of the segment whose domain contains ``frame``."""
    keys = channel.keys
    if not keys or frame <= keys[0].frame:
        return keys[0].interp if keys else "hold"
    for i in range(1, len(keys)):
        if keys[i].frame > frame:
            return keys[i - 1].interp
    return "hold"


# Interp modes under which a plain boundary key is eval-neutral:
# splitting a hold or linear segment reproduces the identical curve.
_BOUNDARY_SAFE = ("hold", "linear")


def _with_boundary(keys: tuple[Keyframe, ...], channel: Channel,
                   frame: int) -> tuple[Keyframe, ...]:
    """Insert a boundary key at ``frame`` unless one exists — the key
    carries the evaluated value and the crossing segment's interp so the
    retained interval stays self-describing.

    Curve-family segments (ease_in_out now, bezier later) get NO plain
    boundary key: a key inside a curve segment re-parameterizes it and
    changes the evaluated output. Their continuity comes from the
    preserved original endpoints (the non-destructive rule); Wave-2
    curves may add segment metadata via the ``curve`` field."""
    if any(k.frame == frame for k in keys):
        return keys
    interp = _segment_interp(channel, frame)
    if interp not in _BOUNDARY_SAFE:
        return keys
    bk = Keyframe(frame=frame, value=evaluate(channel, frame),
                  interp=interp)
    return tuple(sorted((*keys, bk), key=lambda k: k.frame))


def trim_channel(channel: Channel, in_f: int | None, out_f: int | None) -> Channel:
    """Retained-interval semantics for a trim.

    All original keyframes are preserved (non-destructive — re-expansion
    recovers them). Boundary keys are inserted at the new edges so the
    retained interval is self-describing. Returns the post-trim channel;
    the clip's own in/out geometry is updated by the caller.
    """
    out = channel
    if in_f is not None:
        if in_f < 0:
            _fail("trim in_f must be >= 0")
        out = replace(out, keys=_with_boundary(out.keys, channel, in_f))
    if out_f is not None:
        if out_f < 0:
            _fail("trim out_f must be >= 0")
        out = replace(out, keys=_with_boundary(out.keys, channel, out_f))
    return out


def split_channel(channel: Channel, at: int, *,
                  right_id: str | None = None) -> tuple[Channel, Channel]:
    """Split a channel at ``at`` — both halves keep ALL original keys
    plus a boundary key at the split, so each resulting clip reproduces
    the original evaluated animation over its retained interval."""
    if not isinstance(at, int) or at < 0:
        _fail("split frame must be a non-negative integer")
    left = replace(channel, keys=_with_boundary(channel.keys, channel, at))
    right = replace(channel, id=right_id or channel.id,
                    keys=_with_boundary(channel.keys, channel, at))
    return left, right


def move_channel(channel: Channel) -> Channel:
    """Clip move/re-track: the channel is returned UNCHANGED — IA-R02
    stable animation origin. Exists so callers express the intent
    explicitly and tests pin the guarantee."""
    return channel


def duplicate_channel(channel: Channel, *, new_id: str | None = None) -> Channel:
    return replace(channel, id=new_id or channel.id)


# ── Canonical serialization (IA-R05) ─────────────────────────────────


def _canon(v: Any) -> Any:
    """Normalize for canonical JSON: integral floats → ints (matches
    JS number semantics), -0.0 → 0, containers recursed."""
    if isinstance(v, float):
        if not math.isfinite(v):
            _fail("non-finite value is not serializable")
        if v == 0:
            return 0
        return int(v) if v.is_integer() else v
    if isinstance(v, dict):
        return {k: _canon(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_canon(x) for x in v]
    return v


def canonical_json(obj: Any) -> str:
    """Byte-exact canonical serialization shared with the TS mirror:
    sorted keys, no whitespace, integral floats as ints."""
    return json.dumps(_canon(obj), sort_keys=True, separators=(",", ":"))


def channel_to_json(ch: Channel) -> dict:
    return {
        "param": ch.param, "time_domain": ch.time_domain,
        "enabled": ch.enabled, "static_value": ch.static_value,
        "id": ch.id,
        "keys": [{"frame": k.frame, "value": k.value, "interp": k.interp,
                  **({"curve": k.curve} if k.curve is not None else {}),
                  **({"id": k.id} if k.id is not None else {})}
                 for k in ch.keys]}


def channel_from_json(d: dict) -> Channel:
    if not isinstance(d, dict):
        _fail("channel must be an object")
    return Channel(
        param=d.get("param"), time_domain=d.get("time_domain", "clip_local"),
        enabled=bool(d.get("enabled", True)),
        static_value=d.get("static_value"), id=d.get("id"),
        keys=tuple(Keyframe(frame=k.get("frame"), value=k.get("value"),
                            interp=k.get("interp", "linear"),
                            curve=k.get("curve"), id=k.get("id"))
                   for k in d.get("keys", ())))
