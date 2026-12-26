"""AVEP-1-I6 — canonical animation → composite render expressions.

Connects the committed animation channels embedded in ``ade-edl/2``
(``clip_anim_state`` per clip) to the existing single-pass composite
filtergraph. The canonical affine

    M(q) = base + pos + a + R(rot)·S(sx,sy)·(q − a)

is applied to the clip's FITTED rect — exactly the I1 contract's
``transform_matrix`` (T(pos+a)·R·S·T(−a)) composed with the existing
centered-fit base placement, ``base = (W−FW)/2,(H−FH)/2``.

Render mechanics: each animated clip is fit-scaled to FW×FH, converted
to RGBA, padded onto a transparent W×H canvas at the base position, then
remapped by ONE ``geq`` filter whose per-pixel sampling expression is
the INVERSE affine — every output canvas pixel (X,Y) samples the padded
frame at

    q_pad = base + a + (R·S)⁻¹ · (X − base − pos − a, Y − base − pos − a)
    (R·S)⁻¹ = S⁻¹·R⁻¹ = [[cos/sx, sin/sx], [−sin/sy, cos/sy]]

so the forward map is canonical by construction — no ffmpeg rotation or
scale conventions are involved, negative scale = negative-slope sampling
(reflection), and canvas-boundary clipping is exact (out-of-canvas
pixels simply sample outside the transformed image). Opacity folds into
the same geq alpha plane (``alpha(IX,IY)·op``); a clip whose transform
is identity but whose opacity differs uses ``colorchannelmixer`` (const)
or a single-plane ``geq`` (animated) instead of the full remap.

Frame-coordinate semantics at this render boundary (documented):

- ``clip_local`` channels evaluate at integer stored frame
  ``cf − origin_tl_frames`` — identical to ``eval_clip_transform``.
- ``source_content`` channels evaluate the canonical segment rules at
  the EXACT rational source position ``in_frame + cf·src_fps/tl_fps`` —
  never quantized; where that position is integral the result equals
  ``eval_clip_transform`` exactly (the UCC boundary's integer-required
  refusal is a preview-budget rule, not a render semantic — a renderer
  evaluates the committed curve at the true position).
- Reserved domains (composition/normalized) contribute their static
  value, mirroring ``eval_clip_transform``.
- Disabled or key-less channels contribute static_value ?? default.

Inside the clip's own filter stream every per-frame variable is the
clip-local frame ``cf = N + anim_cf0`` (``anim_cf0`` is nonzero only on
the staged submix path, where a clip's stream starts mid-clip).

Refusals are deterministic plan-time ``ValueError``s with actionable
text — committed-but-unrenderable states (a scale of exactly zero on a
rendered frame, malformed/duplicate channels, degenerate fitted
geometry, expression budget overflow) never reach ffmpeg guessing.
"""
from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction
from typing import Any

from app.domain import animation as A

#: Total generated expression text per animated clip — bounds the
#: filter-script growth for pathological key counts (the script travels
#: in a job-dir file, so the bound is generous but finite).
EXPR_BUDGET = 1 << 19  # 512 KiB

#: AVEP-2-I5 — declared render-time evaluation bound: total evaluated
#: output-frame entries across a clip's curve-bearing channels. Custom
#: Bézier segments cannot be emitted as closed-form ffmpeg expressions
#: (canonical evaluation is a parametric curve solved per frame), so
#: each rendered frame inside a Bézier segment contributes ONE exact
#: evaluated leaf to a balanced lookup table; this bound keeps the
#: generated expressions + evaluation work finite. Configurations
#: beyond it refuse at admission with an actionable diagnostic — never
#: a silent linear/ease fallback.
ANIM_EVAL_FRAMES = 8192

_DEG2RAD = math.pi / 180.0

#: Params that form the affine transform (all but opacity).
_TRANSFORM_PARAMS = ("pos_x", "pos_y", "scale_x", "scale_y",
                     "rotation_deg", "anchor_x", "anchor_y")


def _fail(msg: str) -> None:
    raise ValueError(msg)


def _num(v: float | int) -> str:
    """Fixed-point literal for an FFmpeg expression — full double
    precision, never scientific notation (ffmpeg's expr grammar)."""
    if isinstance(v, bool):
        raise AssertionError("bool is not a number")
    if isinstance(v, int):
        return str(v)
    f = float(v)
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    s = repr(f)
    if "e" in s or "E" in s:
        s = format(Decimal(s), "f")
    return s


# ── expression combinators (constant folding) ────────────────────────

Expr = str | float | int


def _is_num(v: Expr) -> bool:
    return not isinstance(v, str)


def _txt(v: Expr) -> str:
    return _num(v) if _is_num(v) else v


def _add(a: Expr, b: Expr) -> Expr:
    if _is_num(a) and _is_num(b):
        return a + b
    if a == 0:
        return b
    if b == 0:
        return a
    return f"({_txt(a)}+{_txt(b)})"


def _sub(a: Expr, b: Expr) -> Expr:
    if _is_num(a) and _is_num(b):
        return a - b
    if b == 0:
        return a
    return f"({_txt(a)}-{_txt(b)})"


def _neg(a: Expr) -> Expr:
    return -a if _is_num(a) else f"(0-{_txt(a)})"


def _mul(a: Expr, b: Expr) -> Expr:
    if _is_num(a) and _is_num(b):
        return a * b
    if a == 0 or b == 0:
        return 0
    if a == 1:
        return b
    if b == 1:
        return a
    return f"({_txt(a)}*{_txt(b)})"


def _div(a: Expr, b: Expr) -> Expr:
    if _is_num(a) and _is_num(b):
        return a / b
    if b == 1:
        return a
    return f"({_txt(a)}/{_txt(b)})"


# ── channel parsing + evaluation (render-boundary semantics) ─────────


def parse_channels(anim: dict[str, Any] | None, clip_id: str
                   ) -> dict[str, A.Channel]:
    """EDL ``animation`` payload → {param: Channel}. Structural
    violations (duplicate param, malformed channel) are hard failures —
    the payload is committed authoritative state."""
    out: dict[str, A.Channel] = {}
    for cd in (anim or {}).get("channels") or []:
        try:
            ch = A.channel_from_json(cd)
        except (A.AnimError, AttributeError, TypeError) as exc:
            _fail(f"clip {clip_id}: malformed animation channel: {exc}")
        if ch.param in out:
            _fail(f"clip {clip_id}: duplicate animation channel "
                  f"for '{ch.param}'")
        out[ch.param] = ch
    return out


def channel_origins(anim: dict[str, Any] | None) -> dict[str, int]:
    """{param: origin_tl_frames} — the origin lives on the persistence
    row, not the Channel object."""
    return {cd["param"]: int(cd.get("origin_tl_frames") or 0)
            for cd in (anim or {}).get("channels") or []
            if isinstance(cd, dict) and cd.get("param") in A.PARAMS}


def _static(ch: A.Channel) -> float:
    return (A.PARAMS[ch.param].default if ch.static_value is None
            else ch.static_value)


def eval_at(ch: A.Channel, t: Fraction | int) -> float:
    """Channel value at frame ``t`` — A.evaluate() for integer t; the
    same canonical segment rules extended to the exact rational domain
    for source_content's fractional positions (never quantized)."""
    if isinstance(t, int):
        return A.evaluate(ch, t)
    if not ch.enabled or not ch.keys:
        return _static(ch)
    keys = ch.keys
    if t <= keys[0].frame:
        return keys[0].value
    if t >= keys[-1].frame:
        return keys[-1].value
    hi = 1
    while keys[hi].frame <= t:
        hi += 1
    lo = keys[hi - 1]
    if lo.interp == "hold":
        return lo.value
    u = (t - lo.frame) / (keys[hi].frame - lo.frame)  # exact Fraction
    if lo.interp == "bezier":
        # Same canonical evaluation, solved at the rational position.
        return A.bezier_segment(keys, hi - 1, float(u))
    if lo.interp == "ease_in_out":
        u = u * u * (3 - 2 * u)
    return float(lo.value + u * (keys[hi].value - lo.value))


def _param_value(ch: A.Channel | None, param: str, cf_expr: str,
                 ctx: dict) -> Expr:
    """Const float or FFmpeg expr (in terms of cf_expr) for one param —
    mirrors eval_clip_transform's per-domain routing."""
    if ch is None:
        return A.PARAMS[param].default
    animated = (ch.enabled and bool(ch.keys)
                and ch.time_domain in ("clip_local", "source_content"))
    if not animated:
        return _static(ch)
    # Constant-fold: keys all carrying one value evaluate to that value
    # at every frame (leading/trailing holds included) — emit the const
    # so provably-neutral channels keep the byte-identical legacy path.
    # A bezier segment is NOT provably constant from endpoint values
    # alone (non-zero tangents arc between equal endpoints) — excluded.
    if (len({k.value for k in ch.keys}) == 1
            and all(k.interp != "bezier" for k in ch.keys)):
        return ch.keys[0].value
    curved = any(k.interp == "bezier" for k in ch.keys)
    if ch.time_domain == "clip_local":
        origin = ctx["origins"].get(param, 0)
        # stored frame = cf − origin (eval_clip_transform semantics)
        f = cf_expr if origin == 0 else f"({cf_expr}-({origin}))"
        return (_piecewise_eval(ch, f, cf_expr, ctx) if curved
                else _piecewise(ch.keys, f))
    # source_content — exact rational source position, never quantized
    in_f, sn, sd = ctx["in_frame"], ctx["sn"], ctx["sd"]
    f = (f"({in_f}+{cf_expr}*{sn})" if sd == 1
         else f"({in_f}+{cf_expr}*{sn}/{sd})")
    return (_piecewise_eval(ch, f, cf_expr, ctx) if curved
            else _piecewise(ch.keys, f))


def _piecewise(keys: tuple[A.Keyframe, ...], f: str) -> str:
    """FFmpeg expression for evaluate() at frame-expr ``f`` — half-open
    segments via lt() so a key frame yields that key's value; flat
    holds outside the key range."""
    n = len(keys)
    if n == 1:
        return _num(keys[0].value)
    expr = _num(keys[-1].value)
    for i in range(n - 2, -1, -1):
        expr = (f"if(lt({f},{keys[i + 1].frame}),"
                f"{_seg(keys[i], keys[i + 1], f)},{expr})")
    return f"if(lte({f},{keys[0].frame}),{_num(keys[0].value)},{expr})"


def _seg(lo: A.Keyframe, hi: A.Keyframe, f: str) -> str:
    if lo.interp == "hold":
        return _num(lo.value)
    if lo.interp == "bezier":
        # AVEP-2-I5: curve-bearing channels route through
        # _piecewise_eval → _eval_table, never here — this stays
        # defense-in-depth so a custom curve can NEVER reach an
        # unqualified linear/ease rendering path silently.
        _fail(f"custom Bézier interpolation (frames "
              f"{lo.frame}..{hi.frame}) must render through the "
              "evaluated-frame path")
    span = hi.frame - lo.frame
    u = f"(({f}-({lo.frame}))/{span})"
    dv = hi.value - lo.value
    body = u if lo.interp == "linear" else f"{u}*{u}*(3-2*{u})"
    return f"{_num(lo.value)}+({_num(dv)})*{body}"


# ── AVEP-2-I5 — evaluated-frame emission for custom Bézier ──────────
#
# Canonical Bézier evaluation is PARAMETRIC: the curve's time component
# B_x(s) is solved for s (bisection) then the value component B_y(s) is
# evaluated — ffmpeg's expression language has no loop/solver, so a
# closed-form emission is impossible. The qualified architecture is
# bounded render-time evaluation: every output frame's channel value is
# computed by the canonical Python evaluator at that frame's EXACT
# position (integer for clip_local, exact Fraction for source_content)
# and emitted as a constant leaf in a balanced ``if(lt())`` lookup.
#
# Exactness: output frames are integral — a leaf per rendered frame is
# the canonical value itself, not an interpolation of it. FFmpeg's
# if() short-circuits the untaken branch, so a balanced tree evaluates
# in O(log n) comparisons per pixel (a linear chain would be O(n)).
# Non-Bézier segments keep their compact closed-form expressions.


def _bst(vals: list[tuple[int, str]], key: str) -> str:
    """Balanced lazy-if lookup over sorted integer keys — O(log n) per
    evaluation. ``vals`` = [(frame, const-text)] covering every key a
    routed frame can take."""
    if len(vals) == 1:
        return vals[0][1]
    m = len(vals) // 2
    return (f"if(lt({key},{vals[m][0]}),"
            f"{_bst(vals[:m], key)},{_bst(vals[m:], key)})")


def _seg_eval_range(ch: A.Channel, lo: A.Keyframe, hi: A.Keyframe,
                    ctx: dict) -> range:
    """Integer range of rendered output positions inside the bezier
    segment lo→hi — the frames that need evaluated leaves.

    clip_local: the table keys on the stored frame f = cf − origin, so
    the range is the segment's stored frames ∩ the rendered span.
    source_content: positions are rational — the table keys on the
    integral output frame cf instead; the cf-range of a segment is
    exact: pos(cf) = in_f + cf·rate is monotonic in cf, so the range is
    [⌈(lo−in)/rate⌉, ⌈(hi−in)/rate⌉) ∩ the rendered span."""
    cf0, span = ctx["cf0"], ctx["span"]
    if ch.time_domain == "clip_local":
        o = ctx["origins"].get(ch.param, 0)
        return range(max(lo.frame, cf0 - o),
                     min(hi.frame, cf0 + span - o))
    in_f, rate = ctx["in_frame"], ctx["rate"]
    return range(max(cf0, math.ceil((Fraction(lo.frame) - in_f) / rate)),
                 min(cf0 + span,
                     math.ceil((Fraction(hi.frame) - in_f) / rate)))


def eval_frame_values(ch: A.Channel, lo: A.Keyframe, hi: A.Keyframe,
                      ctx: dict) -> list[tuple[int, float]]:
    """The (table-key, canonical value) leaves a bezier segment emits.

    clip_local: keys are stored frames; values are A.evaluate() — the
    canonical integer-frame contract, byte-identical to preview.
    source_content: keys are integral output frames cf; values are
    eval_at() at the EXACT rational position in_f + cf·src_fps/tl_fps.
    """
    rng = _seg_eval_range(ch, lo, hi, ctx)
    if ch.time_domain == "clip_local":
        return [(s, A.evaluate(ch, s)) for s in rng]
    in_f, rate = ctx["in_frame"], ctx["rate"]
    return [(cf, eval_at(ch, in_f + cf * rate)) for cf in rng]


def _eval_table(ch: A.Channel, lo: A.Keyframe, hi: A.Keyframe,
                f: str, cf_expr: str, ctx: dict) -> str:
    """Per-output-frame constant table for one bezier segment — each
    leaf is the canonical evaluator's own value at that frame's exact
    position. An empty range is unreachable (no rendered frame lands
    inside the segment) — the endpoint value keeps the expr well-formed.
    """
    vals = eval_frame_values(ch, lo, hi, ctx)
    if not vals:
        return _num(lo.value)
    key = f if ch.time_domain == "clip_local" else cf_expr
    return _bst([(k, _num(v)) for k, v in vals], key)


def _seg_eval(ch: A.Channel, lo: A.Keyframe, hi: A.Keyframe,
              f: str, cf_expr: str, ctx: dict) -> str:
    if lo.interp == "bezier":
        return _eval_table(ch, lo, hi, f, cf_expr, ctx)
    return _seg(lo, hi, f)


def _piecewise_eval(ch: A.Channel, f: str, cf_expr: str,
                    ctx: dict) -> str:
    """_piecewise for a curve-bearing channel — identical outer shape
    (lte/lt thresholds, flat outside the key range); bezier segments
    emit evaluated-frame tables, every other segment keeps its closed
    form."""
    keys = ch.keys
    n = len(keys)
    if n == 1:
        return _num(keys[0].value)
    expr = _num(keys[-1].value)
    for i in range(n - 2, -1, -1):
        expr = (f"if(lt({f},{keys[i + 1].frame}),"
                f"{_seg_eval(ch, keys[i], keys[i + 1], f, cf_expr, ctx)},"
                f"{expr})")
    return f"if(lte({f},{keys[0].frame}),{_num(keys[0].value)},{expr})"


def _eval_entries(ch: A.Channel, ctx: dict) -> int:
    """Evaluated output-frame entries this channel's bezier segments
    contribute — the admission bound's cardinality."""
    total = 0
    keys = ch.keys
    for i in range(len(keys) - 1):
        if keys[i].interp == "bezier":
            total += len(_seg_eval_range(ch, keys[i], keys[i + 1], ctx))
    return total


# ── fitted geometry — replicates scale=…:force_original_aspect_ratio
#    =decrease (force_divisible_by=1): tighter axis fixed, other axis =
#    round-half-away-of-zero (av_rescale NEAR_INF) of the aspect-fit. ──


def fit_dims(src_w: int, src_h: int, w: int, h: int) -> tuple[int, int]:
    if src_w <= 0 or src_h <= 0:
        _fail(f"source has no measurable dimensions ({src_w}x{src_h})")
    if src_w * h > src_h * w:
        return w, int(Fraction(w * src_h, src_w) + Fraction(1, 2))
    return int(Fraction(h * src_w, src_h) + Fraction(1, 2)), h


# ── per-clip render spec ─────────────────────────────────────────────


def clip_anim_spec(c: dict, canvas: dict, tl_fps: Fraction
                   ) -> dict[str, Any] | None:
    """Composite-plan video entry → render spec, or None when the clip
    renders identically to the pre-AVEP path (no channels, or every
    channel resolves to its neutral constant — IA-R04).

    On None the caller emits the byte-identical legacy chain."""
    anim = c.get("animation") or {}
    channels = parse_channels(anim, c["clip_id"])
    if not channels:
        return None
    src_fps = Fraction(int(c.get("src_fps_num") or tl_fps.numerator),
                       int(c.get("src_fps_den") or tl_fps.denominator))
    rate = src_fps / tl_fps
    cf0 = int(c.get("anim_cf0") or 0)
    cf_expr = "N" if cf0 == 0 else f"(N+{cf0})"
    ctx = {
        "in_frame": int(c.get("in_frame") or 0),
        "sn": rate.numerator, "sd": rate.denominator,
        "rate": rate,
        "origins": channel_origins(anim),
        "cf0": cf0,
        "span": int(c["occ_end_frame"]) - int(c["start_frame"]),
    }
    w, h = canvas["width"], canvas["height"]
    fw, fh = fit_dims(int(c.get("src_w") or 0), int(c.get("src_h") or 0),
                      w, h)
    if fw < 1 or fh < 1:
        _fail(f"clip {c['clip_id']}: fitted geometry degenerates to "
              f"{fw}x{fh} on a {w}x{h} canvas")
    vals = {p: _param_value(channels.get(p), p, cf_expr, ctx)
            for p in A.PARAMS}
    if all(_is_num(v) and float(v) == A.PARAMS[p].default
           for p, v in vals.items()):
        return None  # neutral — identical to un-animated output
    # Transform identity needs every affine param constant at default —
    # then IX=X, IY=Y exactly (opacity may still differ).
    t_ident = all(_is_num(vals[p])
                  and float(vals[p]) == A.PARAMS[p].default
                  for p in _TRANSFORM_PARAMS)
    bx, by = (w - fw) / 2.0, (h - fh) / 2.0
    if t_ident:
        ix, iy = "X", "Y"
    else:
        ax = _mul(vals["anchor_x"], fw)
        ay = _mul(vals["anchor_y"], fh)
        rot = vals["rotation_deg"]
        if _is_num(rot):
            cos_t = math.cos(float(rot) * _DEG2RAD)
            sin_t = math.sin(float(rot) * _DEG2RAD)
        else:
            cos_t = f"cos(({rot})*{_num(_DEG2RAD)})"
            sin_t = f"sin(({rot})*{_num(_DEG2RAD)})"
        u = _sub("X", _add(bx, _add(vals["pos_x"], ax)))
        v = _sub("Y", _add(by, _add(vals["pos_y"], ay)))
        ix = _add(bx, _add(ax, _div(_add(_mul(cos_t, u),
                                         _mul(sin_t, v)),
                                    vals["scale_x"])))
        iy = _add(by, _add(ay, _div(_add(_neg(_mul(sin_t, u)),
                                         _mul(cos_t, v)),
                                    vals["scale_y"])))
        ix, iy = _txt(ix), _txt(iy)
    op = vals["opacity"]
    budget = len(ix) + len(iy) + (len(op) if isinstance(op, str) else 0)
    if budget > EXPR_BUDGET:
        _fail(f"clip {c['clip_id']}: animation expression is {budget} "
              f"chars — exceeds the {EXPR_BUDGET}-char render bound")
    return {"fw": fw, "fh": fh, "bx": bx, "by": by,
            "ix": ix, "iy": iy, "op": op, "identity": t_ident,
            "animated": any(isinstance(v, str) for v in vals.values())}


def check_clip_renderable(c: dict, tl_fps: Fraction) -> None:
    """Plan-time refusal for committed-but-unrenderable states.

    Zero scale on ANY rendered clip-local frame: the affine collapses
    to a point — deterministic refusal, never a silent clamp."""
    anim = c.get("animation") or {}
    channels = parse_channels(anim, c["clip_id"])
    if not channels:
        return
    occ0 = int(c["start_frame"])
    occ1 = int(c["occ_end_frame"])
    if occ1 <= occ0:
        return
    src_fps = Fraction(int(c.get("src_fps_num") or tl_fps.numerator),
                       int(c.get("src_fps_den") or tl_fps.denominator))
    rate = src_fps / tl_fps
    origins = channel_origins(anim)
    in_f = int(c.get("in_frame") or 0)
    for param in ("scale_x", "scale_y"):
        ch = channels.get(param)
        animated = (ch is not None and ch.enabled and bool(ch.keys)
                    and ch.time_domain in ("clip_local",
                                           "source_content"))
        if not animated:
            v = _static(ch) if ch is not None \
                else A.PARAMS[param].default
            if v == 0:
                _fail(f"clip {c['clip_id']}: {param} is zero — a "
                      "collapsed transform cannot be rendered")
            continue
        for cf in range(occ1 - occ0):
            if ch.time_domain == "clip_local":
                s = eval_at(ch, cf - origins.get(param, 0))
            else:
                s = eval_at(ch, in_f + cf * rate)
            if s == 0:
                _fail(f"clip {c['clip_id']}: {param} evaluates to zero "
                      f"at clip-local frame {cf} — a collapsed "
                      "transform cannot be rendered")
    # AVEP-2-I5 capability admission: curve-bearing channels render via
    # exact per-frame evaluation — admitted only inside the declared
    # evaluated-frame bound. Fail closed beyond it (no silent fallback
    # to a lower-fidelity curve emission).
    ctx = {"origins": origins, "in_frame": in_f, "rate": rate,
           "cf0": int(c.get("anim_cf0") or 0), "span": occ1 - occ0}
    eval_frames = 0
    for param, ch in channels.items():
        if (ch.enabled and ch.keys
                and ch.time_domain in ("clip_local", "source_content")
                and any(k.interp == "bezier" for k in ch.keys)):
            eval_frames += _eval_entries(ch, ctx)
    if eval_frames > ANIM_EVAL_FRAMES:
        _fail(f"clip {c['clip_id']}: advanced curves require "
              f"{eval_frames} evaluated output frames — exceeds the "
              f"{ANIM_EVAL_FRAMES}-frame render bound; shorten the clip "
              "or the curve-bearing segments")


def clip_chain(c: dict, canvas: dict, tl_fps: Fraction) -> str | None:
    """The filter segment after ``fps=R`` for one composite clip —
    or None for the byte-identical legacy chain."""
    spec = clip_anim_spec(c, canvas, tl_fps)
    if spec is None:
        return None
    w, h = canvas["width"], canvas["height"]
    parts = [
        f"scale=w={spec['fw']}:h={spec['fh']}",
        "format=rgba",
        f"pad={w}:{h}:{_num(spec['bx'])}:{_num(spec['by'])}"
        ":color=0x00000000",
    ]
    ix, iy, op = spec["ix"], spec["iy"], spec["op"]
    if spec["identity"]:
        if isinstance(op, str):
            # geq requires at least one RGB/lum expression — passthrough.
            parts.append(
                f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)'"
                f":a='alpha(X,Y)*({op})'")
        else:
            parts.append(f"colorchannelmixer=aa={_num(op)}")
    else:
        alpha = f"alpha({ix},{iy})"
        if isinstance(op, str):
            alpha += f"*({op})"
        elif float(op) != 1.0:
            alpha += f"*{_num(op)}"
        # geq sample functions CLAMP out-of-range coords to the frame
        # edge (verified on ffmpeg 9.0.2) — the canvas-bounds guard in
        # alpha is what produces transparency beyond the transformed
        # image and vacated canvas. RGB values there are invisible.
        bounds = (f"between({ix},0,{w - 1})"
                  f"*between({iy},0,{h - 1})")
        alpha = f"if({bounds},{alpha},0)"
        parts.append(
            f"geq=r='r({ix},{iy})':g='g({ix},{iy})':b='b({ix},{iy})'"
            f":a='{alpha}'")
    return ",".join(parts)
