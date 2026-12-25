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
curve-family segments (``bezier``) carry their tangent metadata in the
``curve`` field on the endpoint keys and get NO boundary key — their
continuity comes from the preserved original endpoints.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Any

TIME_DOMAINS = ("clip_local", "source_content", "composition", "normalized")
INTERP_MODES = ("hold", "linear", "ease_in_out", "bezier")

# ── AVEP-2-I1 — advanced interpolation contract ──────────────────────
#
# ``interp`` still belongs to the SEGMENT LEAVING a keyframe; tangent
# metadata belongs to the relevant ENDPOINT and rides the keyframe's
# ``curve`` field (reserved since I1). One canonical representation —
# no separately stored normalized control points: each side is
#
#     {"mode": <TANGENT_MODE>, "s": <slope>, "w": <weight>}
#
# where ``s`` is the value-units-per-frame slope of the tangent handle
# and ``w`` the fraction of the segment's frame span the handle
# extends. A bezier segment lo→hi (span = hi.frame − lo.frame) has
# control points
#
#     P0 = (lo.frame, lo.value)
#     P1 = P0 + w_out·span·(1, s_out)
#     P2 = P3 − w_in·span·(1, s_in)
#     P3 = (hi.frame, hi.value)
#
# evaluated parametrically: the frame-to-curve-parameter inversion is
# the bounded solver below — the Bézier parameter is NEVER assumed to
# equal normalized timeline time.
#
# Tangent modes (per side):
#   manual   — authored (s, w) stored.
#   unified  — authored (s, w) stored; the linkage mode: BOTH sides of
#              the key must be unified and carry the same slope (C1).
#              Weights stay per-side.
#   auto     — derived at evaluation: Fritsch–Carlson/PCHIP slope
#              (weighted harmonic mean of the adjacent secants, zero at
#              local extrema and constant neighbours — monotonicity
#              preserving, no accidental overshoot). Boundary keys use
#              the adjacent secant. Weight is DERIVED_WEIGHT.
#   linear   — derived: the slope of the adjacent segment's secant
#              (right segment for "out", left for "in"); a first key's
#              "in" or a last key's "out" resolves to 0. Weight is
#              DERIVED_WEIGHT.
#   flat     — derived: slope 0 at the endpoint. Weight is
#              DERIVED_WEIGHT.
#
# A key without ``curve`` (or without the relevant side) defaults to
# ``auto`` for a bezier segment — and stays inert otherwise. ``curve``
# on a key whose adjacent segment is not bezier is preserved inert
# metadata (never silently discarded).
#
# Weight bound proof (time-monotonicity): with w_in, w_out ∈ [0, 1],
# normalized internal control abscissae are a = w_out and
# b = 1 − w_in ∈ [0, 1], giving
#     x'(u)/3 = a(1−u)² + 2(b−a)u(1−u) + (1−b)u² .
# When handles cross (w_in + w_out > 1 → b < a) the middle Bernstein
# derivative coefficient 2(b−a) is negative, so a coefficientwise
# argument does NOT suffice. Instead: for fixed u the expression is
# AFFINE in (a, b), so its minimum over the square [0,1]² occurs at a
# corner — the four corner values u², 2u(1−u), (1−2u)², (1−u)² are all
# ≥ 0. x' is therefore nonnegative everywhere and vanishes only at
# isolated points (e.g. a=b=1, u=½), so x is strictly increasing and
# uniquely invertible for every valid nonzero-duration segment. w ≤ 1
# is a COMPLETE time-monotonicity guarantee; w > 1 or w < 0 is
# malformed.
TANGENT_MODES = ("manual", "unified", "auto", "linear", "flat")
TANGENT_SIDES = ("in", "out")

# Control distance for derived tangents — one third of the segment run,
# the standard Hermite control distance.
DERIVED_WEIGHT = 1.0 / 3.0

# Built-in deterministic easing registry — canonical unit-segment
# control points (x1,y1,x2,y2) of the cubic-bezier easing curve.
# Applying an easing resolves these to concrete manual (s, w) tangents
# for the actual segment's span and value delta — inspectable canonical
# curve data, not an opaque preset.
EASINGS: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {
    "ease_in":      ((0.42, 0.0),  (1.0, 1.0)),
    "ease_out":     ((0.0, 0.0),   (0.58, 1.0)),
    "ease_in_out":  ((0.42, 0.0),  (0.58, 1.0)),
    "anticipation": ((0.36, 0.0),  (0.66, -0.56)),
    "overshoot":    ((0.34, 1.56), (0.64, 1.0)),
}

# Bound-comparison tolerance for continuous-domain curve validation —
# a curve may exceed a parameter bound by less than this epsilon only
# because of float rounding at an exact-limit extremum (conformance
# tolerance is abs 1e-6; this epsilon is strictly inside it).
_BOUND_EPS = 1e-9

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
    curve: dict | None = None  # AVEP-2-I1 tangent metadata {"in","out"}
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
        for i, k in enumerate(self.keys):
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
            if k.curve is not None:
                _check_curve(k)
        for i in range(len(self.keys) - 1):
            if self.keys[i].interp == "bezier":
                _check_bezier_segment(self.param, self.keys, i)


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
    if lo.interp == "linear":
        return lo.value + t * (keys[hi].value - lo.value)
    if lo.interp == "ease_in_out":
        t = t * t * (3.0 - 2.0 * t)
        return lo.value + t * (keys[hi].value - lo.value)
    if lo.interp == "bezier":
        return bezier_segment(keys, hi - 1, t)
    _fail(f"unknown interp '{lo.interp}'")


def evaluate_transform(channels: dict[str, Channel], frame: int) -> dict[str, float]:
    """All params at ``frame`` — channelled params evaluated, rest neutral."""
    out = dict(NEUTRAL)
    for name, ch in channels.items():
        if name not in PARAMS:
            _fail(f"channel on unknown parameter '{name}'")
        out[name] = evaluate(ch, frame)
    return out


# ── Tangent engine (AVEP-2-I1) ───────────────────────────────────────


def _secant(keys: tuple[Keyframe, ...], i: int) -> float:
    """Slope of segment keys[i]→keys[i+1] in value-units per frame."""
    return ((keys[i + 1].value - keys[i].value)
            / (keys[i + 1].frame - keys[i].frame))


def _auto_slope(keys: tuple[Keyframe, ...], i: int) -> float:
    """Deterministic automatic tangent slope at keys[i].

    Fritsch–Carlson/PCHIP: the weighted harmonic mean of the adjacent
    secants (weights 2h_next+h_prev and h_next+2h_prev handle unequal
    spacing); 0 at local extrema, opposite-sign or zero secants — the
    monotonicity-preserving rule that prevents accidental overshoot.
    Boundary keys take the adjacent secant.
    """
    n = len(keys)
    if n < 2:
        return 0.0
    if i == 0:
        return _secant(keys, 0)
    if i == n - 1:
        return _secant(keys, n - 2)
    dl, dr = _secant(keys, i - 1), _secant(keys, i)
    if dl == 0.0 or dr == 0.0 or (dl < 0) != (dr < 0):
        return 0.0
    hl = keys[i].frame - keys[i - 1].frame
    hr = keys[i + 1].frame - keys[i].frame
    w1 = 2.0 * hr + hl
    w2 = hr + 2.0 * hl
    return (w1 + w2) / (w1 / dl + w2 / dr)


def curve_side(key: Keyframe, side: str) -> dict:
    """The normalized ``curve[side]`` spec — absent → ``auto``."""
    c = key.curve
    if not isinstance(c, dict):
        return {"mode": "auto"}
    sd = c.get(side)
    return sd if isinstance(sd, dict) else {"mode": "auto"}


def resolve_tangent(keys: tuple[Keyframe, ...], i: int, side: str
                    ) -> tuple[float, float]:
    """Resolved (slope, weight) for keys[i]'s ``side`` — the single
    authoritative derivation shared by evaluation, parameter-domain
    validation and governed-edit effect reporting. Assumes a validated
    channel (mode/members checked by _check_curve)."""
    sd = curve_side(keys[i], side)
    mode = sd.get("mode", "auto")
    if mode in ("manual", "unified"):
        return sd["s"], sd["w"]
    if mode == "flat":
        return 0.0, DERIVED_WEIGHT
    if mode == "linear":
        if side == "out":
            s = _secant(keys, i) if i + 1 < len(keys) else 0.0
        else:
            s = _secant(keys, i - 1) if i > 0 else 0.0
        return s, DERIVED_WEIGHT
    return _auto_slope(keys, i), DERIVED_WEIGHT


def _invert_bezier_time(x1: float, x2: float, u: float) -> float:
    """Solve B_x(s) = u for s — deterministic fixed-iteration bracketed
    inversion (48 bisection halvings → ~2⁻⁴⁹ residual bound, far inside
    the conformance tolerance). B_x is monotonic for validated curves
    (w ∈ [0,1] proof in the module contract) so the bracket always
    contracts; endpoints are never reached here (u ∈ (0,1))."""
    lo, hi = 0.0, 1.0
    for _ in range(48):
        s = 0.5 * (lo + hi)
        t = 1.0 - s
        xs = 3.0 * t * t * s * x1 + 3.0 * t * s * s * x2 + s * s * s
        if xs < u:
            lo = s
        else:
            hi = s
    return 0.5 * (lo + hi)


def bezier_segment(keys: tuple[Keyframe, ...], i: int, u: float) -> float:
    """Value of the bezier segment keys[i]→keys[i+1] at normalized
    segment time u ∈ (0,1) — exact endpoints, deterministic segment
    selection, no linear fallback."""
    lo, hi = keys[i], keys[i + 1]
    span = hi.frame - lo.frame
    so, wo = resolve_tangent(keys, i, "out")
    si, wi = resolve_tangent(keys, i + 1, "in")
    s = _invert_bezier_time(wo, 1.0 - wi, u)
    t = 1.0 - s
    y1 = lo.value + wo * span * so
    y2 = hi.value - wi * span * si
    return (t * t * t * lo.value + 3.0 * t * t * s * y1
            + 3.0 * t * s * s * y2 + s * s * s * hi.value)


# ── Curve validation ─────────────────────────────────────────────────


def _check_side(sd: Any, where: str) -> None:
    if not isinstance(sd, dict):
        _fail(f"curve.{where} must be an object")
    extra = set(sd) - {"mode", "s", "w"}
    if extra:
        _fail(f"curve.{where}: unknown field(s) "
              + ", ".join(sorted(extra)))
    mode = sd.get("mode")
    if mode not in TANGENT_MODES:
        _fail(f"curve.{where}: unknown tangent mode {mode!r}")
    if mode in ("manual", "unified"):
        if "s" not in sd or "w" not in sd:
            _fail(f"curve.{where}: {mode} tangents require s and w")
        _finite_number(sd["s"], f"curve.{where}.s")
        w = _finite_number(sd["w"], f"curve.{where}.w")
        if not 0.0 <= w <= 1.0:
            _fail(f"curve.{where}.w: {w} outside [0,1] — the handle "
                  "would cross the segment endpoint (non-monotonic "
                  "time geometry)")
    elif "s" in sd or "w" in sd:
        _fail(f"curve.{where}: derived mode '{mode}' carries no stored "
              "s/w — redundant authoritative state")


def _check_curve(k: Keyframe) -> None:
    c = k.curve
    if not isinstance(c, dict):
        _fail("curve must be an object")
    extra = set(c) - set(TANGENT_SIDES)
    if extra:
        _fail(f"curve: unknown side(s) {', '.join(sorted(extra))}")
    si = c.get("in")
    so = c.get("out")
    if si is not None:
        _check_side(si, "in")
    if so is not None:
        _check_side(so, "out")
    # Linkage: unified is pairwise — both sides, identical slope.
    mi = (si or {}).get("mode")
    mo = (so or {}).get("mode")
    if "unified" in (mi, mo):
        if mi != "unified" or mo != "unified":
            _fail("unified tangents must apply to both sides of a key")
        if si["s"] != so["s"]:
            _fail("unified tangents require equal stored slopes")


def _bezier_y_extrema(keys: tuple[Keyframe, ...], i: int) -> list[float]:
    """All candidate range values of B_y over the segment — endpoints
    plus every interior stationary point (B_y' is quadratic; roots are
    analytic, no sampling)."""
    lo, hi = keys[i], keys[i + 1]
    span = hi.frame - lo.frame
    so, wo = resolve_tangent(keys, i, "out")
    si, wi = resolve_tangent(keys, i + 1, "in")
    y0, y3 = lo.value, hi.value
    y1 = y0 + wo * span * so
    y2 = y3 - wi * span * si
    d0, d1, d2 = y1 - y0, y2 - y1, y3 - y2
    vals = [y0, y3]
    a = d0 - 2.0 * d1 + d2
    b = 2.0 * (d1 - d0)
    roots: list[float] = []
    if a == 0.0:
        if b != 0.0:
            roots.append(-d0 / b)
    else:
        disc = b * b - 4.0 * a * d0
        if disc > 0.0:
            r = math.sqrt(disc)
            roots += [(-b + r) / (2.0 * a), (-b - r) / (2.0 * a)]
        elif disc == 0.0:
            roots.append(-b / (2.0 * a))
    for s in roots:
        if 0.0 < s < 1.0:
            t = 1.0 - s
            vals.append(t * t * t * y0 + 3.0 * t * t * s * y1
                        + 3.0 * t * s * s * y2 + s * s * s * y3)
    return vals


def _check_bezier_segment(param: str, keys: tuple[Keyframe, ...],
                          i: int) -> None:
    """Continuous parameter-domain validation for the bezier segment
    keys[i]→keys[i+1] — analytic extrema, not frame sampling."""
    lo, hi = keys[i], keys[i + 1]
    spec = PARAMS[param]
    vals = _bezier_y_extrema(keys, i)
    if spec.minimum is not None:
        eps = _BOUND_EPS * max(1.0, abs(spec.minimum))
        for v in vals:
            if v < spec.minimum - eps:
                _fail(f"{param}: bezier segment frames "
                      f"{lo.frame}->{hi.frame} overshoots the minimum "
                      f"{spec.minimum} (reaches {v})")
    if spec.maximum is not None:
        eps = _BOUND_EPS * max(1.0, abs(spec.maximum))
        for v in vals:
            if v > spec.maximum + eps:
                _fail(f"{param}: bezier segment frames "
                      f"{lo.frame}->{hi.frame} overshoots the maximum "
                      f"{spec.maximum} (reaches {v})")
    if param in ("scale_x", "scale_y"):
        # Every extremum is known: a mixed-sign set is a continuous
        # crossing; an extremum within epsilon of zero is a continuous
        # touch (the singular state is captured even when float
        # evaluation lands a hair to either side of exact zero). A
        # consistently negative set is a VALID reflected-scale curve.
        eps = _BOUND_EPS * max(1.0, max(abs(v) for v in vals))
        pos = [v > 0.0 for v in vals]
        touch = any(abs(v) <= eps for v in vals)
        if touch or (any(pos) and not all(pos)):
            _fail(f"{param}: bezier segment frames "
                  f"{lo.frame}->{hi.frame} crosses or touches zero — "
                  "a singular scale state cannot be authored")


def check_curve_dict(curve: Any) -> dict | None:
    """Structural validation for a staged ``curve`` payload — the same
    rules _check_curve enforces on stored state. Returns the dict for
    storage; ``None`` passes through (no metadata)."""
    if curve is None:
        return None
    _check_curve(Keyframe(frame=0, value=0.0, curve=curve))
    return curve


def easing_tangents(name: str, v0: float, v1: float, span: int
                    ) -> tuple[dict, dict]:
    """Resolve a built-in easing to concrete manual (s, w) side specs
    for a segment (v0→v1 over ``span`` frames) — deterministic, so the
    governed proposal shows the exact authored curve data."""
    if name not in EASINGS:
        _fail(f"unknown easing '{name}' — supported: "
              + ", ".join(sorted(EASINGS)))
    (x1, y1), (x2, y2) = EASINGS[name]
    dv = v1 - v0
    so = y1 * dv / (x1 * span) if x1 > 0.0 else 0.0
    si = (1.0 - y2) * dv / ((1.0 - x2) * span) if x2 < 1.0 else 0.0
    return ({"mode": "manual", "s": so, "w": x1},
            {"mode": "manual", "s": si, "w": 1.0 - x2})


def derived_tangent_report(keys: tuple[Keyframe, ...], i: int
                           ) -> list[dict]:
    """Resolved tangent state for keys[i] — the inspectable readout of
    each side's mode and effective (s,w) after derivation, for the
    governed surface and effect reporting."""
    out = []
    for side in ("in", "out"):
        sd = curve_side(keys[i], side)
        s, w = resolve_tangent(keys, i, side)
        out.append({"side": side, "mode": sd.get("mode", "auto"),
                    "s": s, "w": w})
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

    Curve-family segments (ease_in_out, bezier) get NO plain boundary
    key: a key inside a curve segment re-parameterizes it and changes
    the evaluated output. Their continuity comes from the preserved
    original endpoints (the non-destructive rule)."""
    if any(k.frame == frame for k in keys):
        return keys
    # Neighbor-dependent tangent modes (auto: Fritsch–Carlson over the
    # surrounding keys; linear: secant to the adjacent key) make a new
    # key a potential neighborhood change that silently re-shapes a
    # resolved bezier segment — a lifecycle operation must never alter
    # the visible curve, so no boundary key is inserted while any
    # bezier segment endpoint still resolves through neighbors. Fixed
    # tangents (manual, unified, flat) are unaffected by added
    # neighbors; non-bezier channels carry no tangent semantics at all.
    def _neighbor_dependent(k: Keyframe, side: str) -> bool:
        return curve_side(k, side).get("mode", "auto") in (
            "auto", "linear")
    if any((k.interp == "bezier" and _neighbor_dependent(k, "out"))
           or (i > 0 and keys[i - 1].interp == "bezier"
               and _neighbor_dependent(k, "in"))
           for i, k in enumerate(keys)):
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
