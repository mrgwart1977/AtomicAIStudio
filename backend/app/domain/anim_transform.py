"""AVEP-2-I3 — shared authoritative planner for advanced keyframe
operations (``anim.transform``).

One op = one clip. ``family`` selects the transformation; ``targets``
name the affected channel key sets (canonical keyframe identities —
never frames alone). The planner computes each channel's FINAL key
arrangement in one step, so simultaneous permutations are validated as
a whole — a legitimate reordering is never refused merely because an
intermediate sequential position is occupied (sequential anim.move
batches cannot express that). Collision with keys outside the
transformed set refuses by default; ``replace`` requires the explicit
flag and discloses the displaced identities.

The request and the effects ride the identical UCC path as every anim
op — ``plan_ops`` stages them on the persisted-shape state, preview
shows the real refusal, commit writes once per clip under one timeline
revision. Mathe­matics live here (Python authoritative); the frontend
only sends families/parameters and renders the reported effects.

Frame conventions: key positions are stored channel frames. Explicit
frame parameters (scale pivot, paste position) follow the existing
op convention — the channel's declared-domain semantic (displayed
clip-local frame / absolute source frame) resolved per channel.
"""
from __future__ import annotations

import copy
import math
from fractions import Fraction
from typing import Any

from app.domain import animation as A
from app.domain.anim_store import (
    _derived_tangents,
    _fail,
    _find_channel,
    _op_bool,
    _op_curve,
    _op_frame_domain,
    _op_int,
    _op_interp,
    _op_param_target,
    _op_str,
    _resolve_frame,
    _tangent_recompute,
    _validate_staged_channel,
)

TRANSFORM_FAMILIES = (
    "scale", "reverse", "stagger", "distribute", "ripple", "paste")

# Explicit bounded resource limit for the bulk contract — total key
# positions a single op may move/create (mirrors the batch bound so a
# transform can never exceed one atomic commit's envelope).
TRANSFORM_MAX_KEYS = 128

_ROUNDING = ("exact", "round")
_DIRECTIONS = ("forward", "backward")
_PIVOT_KINDS = ("first", "last", "center", "frame")

# Versioned animation-key clipboard contract (family F). Relative
# timing is carried in the source channel's declared-domain frames and
# converted through explicit fps rates — no silent quantization.
CLIPBOARD_VERSION = 1


# ---------- envelope + parameter normalization ----------------------

def _targets(raw: Any) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        _fail("targets must be a non-empty list")
    out = []
    for i, t in enumerate(raw):
        if not isinstance(t, dict):
            _fail(f"target {i} must be an object")
        extra = set(t) - {"param", "channel_id", "key_ids", "group"}
        if extra:
            _fail(f"target {i}: unknown field(s) "
                  + ", ".join(sorted(extra)))
        param, channel_id = _op_param_target(t, required=True)
        key_ids = t.get("key_ids", [])
        if not isinstance(key_ids, list) or not key_ids:
            _fail(f"target {i}: key_ids must be a non-empty list")
        ids = [_op_str(k, f"target {i} key id") for k in key_ids]
        if len(set(ids)) != len(ids):
            _fail(f"target {i}: duplicate key ids")
        o = {"param": param, "channel_id": channel_id, "key_ids": ids}
        if t.get("group") is not None:
            o["group"] = _op_int(t["group"], f"target {i} group",
                                 0, 1 << 30)
        out.append(o)
    return out


def _clipboard(raw: Any) -> dict:
    if not isinstance(raw, dict):
        _fail("data must be an object")
    extra = set(raw) - {"version", "channels"}
    if extra:
        _fail("data: unknown field(s) " + ", ".join(sorted(extra)))
    ver = raw.get("version")
    if not isinstance(ver, int) or isinstance(ver, bool) \
            or ver < 1 or ver > CLIPBOARD_VERSION:
        _fail(f"unsupported clipboard version {ver!r}")
    channels = raw.get("channels")
    if not isinstance(channels, list) or not channels:
        _fail("data.channels must be a non-empty list")
    out = []
    for i, cd in enumerate(channels):
        if not isinstance(cd, dict):
            _fail(f"data channel {i} must be an object")
        extra = set(cd) - {"param", "time_domain", "fps_num",
                           "fps_den", "keys"}
        if extra:
            _fail(f"data channel {i}: unknown field(s) "
                  + ", ".join(sorted(extra)))
        param = _op_str(cd.get("param"), f"data channel {i} param")
        if param not in A.PARAMS:
            _fail(f"data channel {i}: unknown parameter '{param}'")
        dom = cd.get("time_domain", "clip_local")
        if dom not in ("clip_local", "source_content"):
            _fail(f"data channel {i}: time_domain '{dom}' is not an "
                  "operational paste source")
        fn = _op_int(cd.get("fps_num"), f"data channel {i} fps_num",
                     1, 1 << 30)
        fd = _op_int(cd.get("fps_den"), f"data channel {i} fps_den",
                     1, 1 << 30)
        keys = cd.get("keys")
        if not isinstance(keys, list) or not keys:
            _fail(f"data channel {i}: keys must be a non-empty list")
        oks = []
        prev = -1
        for j, kd in enumerate(keys):
            if not isinstance(kd, dict):
                _fail(f"data channel {i} key {j} must be an object")
            extra = set(kd) - {"dt", "value", "interp", "curve"}
            if extra:
                _fail(f"data channel {i} key {j}: unknown field(s) "
                      + ", ".join(sorted(extra)))
            dt = _op_int(kd.get("dt"), f"data channel {i} key {j} dt",
                         0, 1 << 30)
            if dt <= prev:
                _fail(f"data channel {i}: key dt must be strictly "
                      "increasing")
            prev = dt
            try:
                value = A.validate_params({param: kd.get("value")})[param]
            except A.AnimError as exc:
                _fail(f"data channel {i} key {j}: {exc}")
            ok: dict[str, Any] = {"dt": dt, "value": value,
                                  "interp": _op_interp(
                                      kd.get("interp", "linear"),
                                      f"data channel {i} key {j} interp")}
            if kd.get("curve") is not None:
                ok["curve"] = _op_curve(
                    kd["curve"], f"data channel {i} key {j} curve")
            oks.append(ok)
        out.append({"param": param, "time_domain": dom,
                    "fps": Fraction(fn, fd), "keys": oks})
    return {"version": ver, "channels": out}


def normalize(raw: dict, idx: int) -> dict:
    """Field-level validation for one anim.transform op."""
    extra = set(raw) - {
        "op", "clip_id", "family", "targets", "factor", "pivot",
        "rounding", "interval", "direction", "start", "delta",
        "include_subsequent", "at_frame", "frame_domain", "data",
        "map", "replace"}
    if extra:
        _fail(f"operation {idx}: unknown field(s) "
              + ", ".join(sorted(extra)))
    family = _op_str(raw.get("family"), "family")
    if family not in TRANSFORM_FAMILIES:
        _fail(f"family must be one of {', '.join(TRANSFORM_FAMILIES)}")
    o: dict[str, Any] = {
        "op": "anim.transform", "clip_id": _op_str(
            raw.get("clip_id"), "clip_id"),
        "family": family}
    if raw.get("rounding") is not None:
        if raw["rounding"] not in _ROUNDING:
            _fail("rounding must be 'exact' or 'round'")
        o["rounding"] = raw["rounding"]
    if raw.get("replace") is not None:
        o["replace"] = _op_bool(raw["replace"], "replace")

    if family == "scale":
        o["targets"] = _targets(raw.get("targets"))
        f = raw.get("factor")
        if isinstance(f, bool) or not isinstance(f, (int, float)) \
                or not math.isfinite(f) or not (f > 0):
            _fail("factor must be a positive finite number")
        # Exact intent: the decimal the caller wrote, as a rational.
        o["factor"] = Fraction(str(f))
        p = raw.get("pivot") or {"kind": "first"}
        if not isinstance(p, dict):
            _fail("pivot must be an object")
        extra = set(p) - {"kind", "frame"}
        if extra:
            _fail("pivot: unknown field(s) " + ", ".join(sorted(extra)))
        kind = p.get("kind", "first")
        if kind not in _PIVOT_KINDS:
            _fail(f"pivot.kind must be one of {', '.join(_PIVOT_KINDS)}")
        o["pivot"] = {"kind": kind}
        if kind == "frame":
            o["pivot"]["frame"] = _op_int(
                p.get("frame"), "pivot.frame", -(1 << 30), 1 << 30)
        o["frame_domain"] = (_op_frame_domain(raw["frame_domain"])
                             if raw.get("frame_domain") is not None
                             else None)
    elif family == "reverse":
        o["targets"] = _targets(raw.get("targets"))
    elif family == "stagger":
        o["targets"] = _targets(raw.get("targets"))
        o["interval"] = _op_int(raw.get("interval"), "interval",
                                -(1 << 30), 1 << 30)
        d = raw.get("direction", "forward")
        if d not in _DIRECTIONS:
            _fail("direction must be 'forward' or 'backward'")
        o["direction"] = d
        o["start"] = (_op_int(raw["start"], "start", -(1 << 30), 1 << 30)
                      if raw.get("start") is not None else 0)
    elif family == "distribute":
        o["targets"] = _targets(raw.get("targets"))
    elif family == "ripple":
        o["targets"] = _targets(raw.get("targets"))
        d = _op_int(raw.get("delta"), "delta", -(1 << 30), 1 << 30)
        if d == 0:
            _fail("delta must be non-zero")
        o["delta"] = d
        if raw.get("include_subsequent") is not None:
            o["include_subsequent"] = _op_bool(
                raw["include_subsequent"], "include_subsequent")
    else:  # paste
        o["data"] = _clipboard(raw.get("data"))
        o["at_frame"] = _op_int(raw.get("at_frame"), "at_frame",
                                0, 1 << 30)
        o["frame_domain"] = (_op_frame_domain(raw["frame_domain"])
                             if raw.get("frame_domain") is not None
                             else None)
        if raw.get("map") is not None:
            if not isinstance(raw["map"], list):
                _fail("map must be a list")
            o["map"] = []
            for i, m in enumerate(raw["map"]):
                if not isinstance(m, dict):
                    _fail(f"map {i} must be an object")
                extra = set(m) - {"source_param", "target_param"}
                if extra:
                    _fail(f"map {i}: unknown field(s) "
                          + ", ".join(sorted(extra)))
                sp = _op_str(m.get("source_param"),
                             f"map {i} source_param")
                tp = m.get("target_param", sp)
                tp = _op_str(tp, f"map {i} target_param")
                if tp not in A.PARAMS:
                    _fail(f"map {i}: unknown target parameter '{tp}'")
                if tp != sp:
                    _fail(f"map {i}: '{sp}' → '{tp}' maps across "
                          "parameters with different units — refused")
                o["map"].append({"source_param": sp, "target_param": tp})
    n_keys = sum(len(t["key_ids"]) for t in o.get("targets", ()))
    if family == "paste":
        n_keys = sum(len(c["keys"]) for c in o["data"]["channels"])
    if n_keys > TRANSFORM_MAX_KEYS:
        _fail(f"at most {TRANSFORM_MAX_KEYS} key positions per "
              f"transform (got {n_keys})")
    return o


# ---------- staged helpers -------------------------------------------

def _target(state: dict, clip, t: dict) -> dict:
    """Resolve a target channel — identity by channel_id or param —
    and enforce the operational-domain boundary exactly like the
    channel-level ops: composition/normalized channels are
    representation-reserved, never transformed."""
    chd = _find_channel(state, t["param"], t["channel_id"])
    if chd is None:
        _fail(f"channel not found on clip '{clip.id}'")
    if chd["time_domain"] not in ("clip_local", "source_content"):
        _fail(f"channel '{chd.get('id')}' uses reserved time domain "
              f"'{chd['time_domain']}' — editing it is not supported")
    return chd


def _sel(chd: dict, key_ids: list[str]) -> list[int]:
    """Sorted key indices for the explicit identity list."""
    by_id = {k.get("id"): i for i, k in enumerate(chd["keys"])}
    idx = []
    for kid in key_ids:
        if kid not in by_id:
            _fail(f"keyframe '{kid}' not found on channel "
                  f"'{chd.get('id')}'")
        idx.append(by_id[kid])
    return sorted(idx)


def _side(key: dict, side: str) -> dict | None:
    c = key.get("curve")
    return c.get(side) if isinstance(c, dict) and \
        isinstance(c.get(side), dict) else None


def _put_side(key: dict, side: str, sd: dict) -> None:
    c = dict(key.get("curve") or {})
    c[side] = sd
    key["curve"] = c


def _bake_unified(key: dict, notes: list[str]) -> None:
    """A unified pair whose transformed slopes diverged is baked to
    manual per-side (shape-preserving, disclosed) — the contract
    forbids an unequal unified pair."""
    i, o_ = _side(key, "in"), _side(key, "out")
    if i and o_ and i.get("mode") == "unified" \
            and o_.get("mode") == "unified" and i["s"] != o_["s"]:
        _put_side(key, "in", {"mode": "manual", "s": i["s"],
                              "w": i["w"]})
        _put_side(key, "out", {"mode": "manual", "s": o_["s"],
                               "w": o_["w"]})
        notes.append("unified tangents baked to manual — the "
                     "transform changed the two sides' slopes "
                     "asymmetrically")


def _segs_of(chd: dict, idxs) -> list[dict]:
    """Adjacent segment identities around moved keys — the boundary
    disclosure for partial selections."""
    out = []
    keys = chd["keys"]
    for i in idxs:
        for j in (i - 1, i):
            if 0 <= j < len(keys) - 1 and (
                    j not in idxs or j + 1 not in idxs):
                out.append({"left_key_id": keys[j].get("id"),
                            "right_key_id": keys[j + 1].get("id"),
                            "interp": keys[j].get("interp", "linear")})
    return out


def _final(chd: dict, eff: dict, pre: dict, notes: list[str]) -> None:
    """Post-transform channel validation + derived-tangent report —
    the identical invariants every mutating op enforces."""
    _validate_staged_channel(chd)
    rec = _tangent_recompute(pre, _derived_tangents(chd), chd)
    if rec:
        eff["auto_recomputed"] = rec
    if notes:
        eff["notes"] = notes


# ---------- family implementations ------------------------------------

def _scale(state: dict, clip, tl_fps: Fraction, o: dict) -> dict:
    k = o["factor"]
    rounding = o.get("rounding", "exact")
    replace = o.get("replace", False)
    pkind = o["pivot"]["kind"]

    # Resolve the pivot across the UNION of targeted frames so a
    # multi-channel scale shares one affine centre.
    tsets = []
    all_frames: list[int] = []
    seen: set[str] = set()
    for t in o["targets"]:
        chd = _target(state, clip, t)
        if chd["id"] in seen:
            _fail(f"channel '{chd['id']}' targeted twice — one "
                  "selection per channel per transform")
        seen.add(chd["id"])
        idx = _sel(chd, t["key_ids"])
        tsets.append((chd, idx))
        all_frames += [chd["keys"][i]["frame"] for i in idx]
    if pkind == "frame":
        piv = Fraction(o["pivot"]["frame"])
        piv_display = True  # resolved per channel below
    elif pkind == "center":
        piv = (Fraction(min(all_frames)) + Fraction(max(all_frames))) / 2
        piv_display = False
    else:
        piv = Fraction(min(all_frames) if pkind == "first"
                       else max(all_frames))
        piv_display = False

    effects: list[dict] = []
    for chd, idx in tsets:
        eff: dict[str, Any] = {"channel_id": chd["id"],
                               "param": chd["param"]}
        notes: list[str] = []
        p = (_resolve_pivot(clip, tl_fps, chd, o) if piv_display
             else piv)
        pre = _derived_tangents(chd)
        keys = chd["keys"]
        sel = set(idx)
        new_pos: dict[int, int] = {}
        rounded: list[dict] = []
        for i in idx:
            t_new = p + k * (Fraction(keys[i]["frame"]) - p)
            if t_new.denominator != 1:
                if rounding == "exact":
                    _fail(f"{chd['param']}: frame {keys[i]['frame']} "
                          f"scales to non-integral {float(t_new)} — "
                          "exact integer placement is impossible at "
                          "this factor/pivot; pass rounding='round' to "
                          "adopt reviewed nearest-frame placement")
                r = int(t_new + Fraction(1, 2))
                rounded.append({"key_id": keys[i].get("id"),
                                "exact": float(t_new), "placed": r})
                t_new = Fraction(r)
            new_pos[i] = int(t_new)
        if rounded:
            eff["rounding"] = rounded
            notes.append("rounding='round' — non-integral positions "
                         "placed at the nearest frame (disclosed)")
        # Slope transform: s' = s · (old span / new span) per OWNING
        # segment; w preserved (normalized weights are affine-stable).
        # Old spans are captured BEFORE the simultaneous placement —
        # the keys' frame fields are still pre-move here.
        frames_old = {i: keys[i]["frame"] for i in range(len(keys))}
        frames_new = {i: new_pos.get(i, keys[i]["frame"])
                      for i in range(len(keys))}
        displaced = _place(chd, new_pos, sel, replace)
        def _span(frames, j):
            return frames[j + 1] - frames[j]
        for i in idx:
            key = keys[i]
            for side, j in (("in", i - 1), ("out", i)):
                sd = _side(key, side)
                if not sd or sd.get("mode") not in ("manual", "unified"):
                    continue
                if j < 0 or j + 1 >= len(keys):
                    continue
                os_ = _span(frames_old, j)
                ns = _span(frames_new, j)
                if os_ <= 0 or ns <= 0:
                    continue
                sd2 = dict(sd)
                sd2["s"] = sd["s"] * os_ / ns
                _put_side(key, side, sd2)
            _bake_unified(key, notes)
        eff.update(action="scale_keys", factor=float(k),
                   pivot=str(p), moved_keys=len(idx),
                   displaced_key_ids=displaced,
                   boundary_segments=_segs_of(chd, idx))
        _final(chd, eff, pre, notes)
        effects.append(eff)
    return effects


def _resolve_pivot(clip, tl_fps: Fraction, chd: dict, o: dict) -> Fraction:
    """An explicit pivot frame in the channel's declared-domain
    semantic — a clip-local displayed frame for clip_local channels,
    an absolute source frame for source_content channels (the playhead
    resolves client-side before the op is sent)."""
    return Fraction(_resolve_frame(
        clip, tl_fps, chd, o["pivot"]["frame"], o["frame_domain"]))


def _reverse(state: dict, clip, tl_fps: Fraction, o: dict) -> dict:
    del tl_fps
    effects: list[dict] = []
    for t in o["targets"]:
        chd = _target(state, clip, t)
        keys = chd["keys"]
        idx = _sel(chd, t["key_ids"])
        eff: dict[str, Any] = {"channel_id": chd["id"],
                               "param": chd["param"]}
        notes: list[str] = []
        t_lo, t_hi = keys[idx[0]]["frame"], keys[idx[-1]]["frame"]
        # Contiguity: every key inside the reversed span must be in
        # the selection — an unselected interior key would make the
        # segment ownership of the reversal ambiguous.
        in_span = [j for j in range(len(keys))
                   if t_lo <= keys[j]["frame"] <= t_hi]
        if set(in_span) != set(idx):
            _fail(f"{chd['param']}: reversal requires a contiguous "
                  "selection — every keyframe inside "
                  f"[{t_lo}, {t_hi}] must be selected")
        # Internal hold segments are unrepresentable in exact
        # reversal: hold anchors the held value at the LEAVING key;
        # reversed, the value would need anchoring at the arriving
        # key — no canonical interp expresses that. Refused, not
        # approximated.
        for j in range(len(idx) - 1):
            if keys[idx[j]].get("interp", "linear") == "hold":
                _fail(f"{chd['param']}: segment "
                      f"{keys[idx[j]]['frame']}→"
                      f"{keys[idx[j + 1]]['frame']} is 'hold' — an "
                      "exact reversed hold is not representable in "
                      "the canonical contract (the held value anchors "
                      "at the leaving key); split or convert the "
                      "segment first")
        pre = _derived_tangents(chd)
        centre = t_lo + t_hi
        n = len(idx)
        for rank, j in enumerate(idx):
            key = keys[j]
            key["frame"] = centre - key["frame"]
            # Interp ownership transfers to the reversed leaving key:
            # segment K_{rank}→K_{rank+1} becomes rev(K_{rank+1})→
            # rev(K_{rank}) — its interp rides rev(K_{rank+1}). The
            # right-boundary key (image of the first selected) takes
            # the LAST selected key's interp: the boundary segment
            # leaving that position previously left that key — its
            # interp is preserved verbatim (exact round-trip).
            key["_interp_new"] = (
                keys[idx[-1]].get("interp", "linear") if rank == 0
                else keys[idx[rank - 1]].get("interp", "linear"))
            # Sides exchange, slopes negate; normalized weights
            # transfer verbatim (segment span is unchanged).
            cur = key.get("curve")
            if isinstance(cur, dict):
                newc: dict[str, Any] = {}
                si, so = cur.get("in"), cur.get("out")
                if isinstance(so, dict):
                    newc["in"] = {"mode": so.get("mode", "auto"),
                                  **({"s": -so["s"], "w": so["w"]}
                                     if so.get("mode")
                                     in ("manual", "unified") else {})}
                if isinstance(si, dict):
                    newc["out"] = {"mode": si.get("mode", "auto"),
                                   **({"s": -si["s"], "w": si["w"]}
                                      if si.get("mode")
                                      in ("manual", "unified") else {})}
                key["curve"] = newc or None
                if key["curve"] is None:
                    key.pop("curve")
        for j in idx:
            keys[j]["interp"] = keys[j].pop("_interp_new")
            _bake_unified(keys[j], notes)
        keys.sort(key=lambda k: k["frame"])
        affected_ids = {keys[j].get("id") for j in idx}
        boundary = {i for i, k in enumerate(keys)
                    if k.get("id") in affected_ids}
        eff.update(action="reverse_keys",
                   span=[t_lo, t_hi], moved_keys=n,
                   boundary_segments=_segs_of(chd, boundary))
        _final(chd, eff, pre, notes)
        effects.append(eff)
    return effects


def _stagger(state: dict, clip, tl_fps: Fraction, o: dict) -> dict:
    interval, start = o["interval"], o["start"]
    sign = 1 if o["direction"] == "forward" else -1
    replace = o.get("replace", False)
    seen: set[str] = set()
    effects: list[dict] = []
    for pos, t in enumerate(o["targets"]):
        chd = _target(state, clip, t)
        if chd["id"] in seen:
            _fail(f"channel '{chd['id']}' targeted twice — one group "
                  "per channel per stagger")
        seen.add(chd["id"])
        g = t.get("group", pos)
        delta = sign * (start + g * interval)
        idx = _sel(chd, t["key_ids"])
        pre = _derived_tangents(chd)
        keys = chd["keys"]
        displaced = _place(
            chd, {i: keys[i]["frame"] + delta for i in idx},
            set(idx), replace)
        eff: dict[str, Any] = {"channel_id": chd["id"],
                               "param": chd["param"],
                               "action": "stagger_keys",
                               "group": g, "delta": delta,
                               "moved_keys": len(idx),
                               "displaced_key_ids": displaced,
                               "boundary_segments": _segs_of(chd, idx)}
        _final(chd, eff, pre, [])
        effects.append(eff)
    return effects


def _distribute(state: dict, clip, tl_fps: Fraction, o: dict) -> dict:
    replace = o.get("replace", False)
    seen: set[str] = set()
    effects: list[dict] = []
    for t in o["targets"]:
        chd = _target(state, clip, t)
        if chd["id"] in seen:
            _fail(f"channel '{chd['id']}' targeted twice — one "
                  "selection per channel per transform")
        seen.add(chd["id"])
        keys = chd["keys"]
        idx = _sel(chd, t["key_ids"])
        n = len(idx)
        if n < 3:
            _fail(f"{chd['param']}: distribution needs at least 3 "
                  "selected keys (endpoints stay fixed)")
        first, last = keys[idx[0]]["frame"], keys[idx[-1]]["frame"]
        span = last - first
        if span < n - 1:
            _fail(f"{chd['param']}: insufficient frame capacity — "
                  f"{n} keys cannot occupy distinct integer frames "
                  f"inside a span of {span}")
        eff: dict[str, Any] = {"channel_id": chd["id"],
                               "param": chd["param"]}
        notes: list[str] = []
        pre = _derived_tangents(chd)
        new_pos: dict[int, int] = {}
        placed: list[int] = []
        for r in range(n):
            ideal = Fraction(first) + Fraction(r * span, n - 1)
            pos = int(ideal + Fraction(1, 2))
            # Remainder policy: never place before the previous key —
            # monotone allocation guarantees distinct integer frames
            # given span ≥ n−1.
            if placed and pos <= placed[-1]:
                pos = placed[-1] + 1
            placed.append(pos)
            new_pos[idx[r]] = pos
        if any(keys[idx[r]]["frame"] != placed[r] for r in range(n)):
            eff["placement"] = [
                {"key_id": keys[idx[r]].get("id"),
                 "from": keys[idx[r]]["frame"], "to": placed[r]}
                for r in range(n)]
        frames_old = {i: keys[i]["frame"] for i in range(len(keys))}
        frames_new = {i: new_pos.get(i, keys[i]["frame"])
                      for i in range(len(keys))}
        displaced = _place(chd, new_pos, set(idx), replace)
        for i in idx:
            key = keys[i]
            for side, j in (("in", i - 1), ("out", i)):
                sd = _side(key, side)
                if not sd or sd.get("mode") not in ("manual", "unified"):
                    continue
                if j < 0 or j + 1 >= len(keys):
                    continue
                os_ = frames_old[j + 1] - frames_old[j]
                ns = frames_new[j + 1] - frames_new[j]
                if os_ <= 0 or ns <= 0:
                    continue
                sd2 = dict(sd)
                sd2["s"] = sd["s"] * os_ / ns
                _put_side(key, side, sd2)
            _bake_unified(key, notes)
        notes.append("derived tangents re-derive on the new "
                     "durations — reported below; boundary segments "
                     "listed for disclosure")
        eff.update(action="distribute_keys",
                   span=[first, last], moved_keys=n,
                   displaced_key_ids=displaced,
                   boundary_segments=_segs_of(chd, idx))
        _final(chd, eff, pre, notes)
        effects.append(eff)
    return effects


def _ripple(state: dict, clip, tl_fps: Fraction, o: dict) -> dict:
    delta = o["delta"]
    subsequent = o.get("include_subsequent", True)
    replace = o.get("replace", False)
    seen: set[str] = set()
    effects: list[dict] = []
    for t in o["targets"]:
        chd = _target(state, clip, t)
        if chd["id"] in seen:
            _fail(f"channel '{chd['id']}' targeted twice — one "
                  "selection per channel per transform")
        seen.add(chd["id"])
        keys = chd["keys"]
        idx = set(_sel(chd, t["key_ids"]))
        boundary = max(keys[i]["frame"] for i in idx)
        affected = set(idx)
        if subsequent:
            affected |= {i for i in range(len(keys))
                         if keys[i]["frame"] > boundary}
        retained = [keys[i] for i in range(len(keys))
                    if i not in affected]
        pre = _derived_tangents(chd)
        new_pos = {i: keys[i]["frame"] + delta for i in affected}
        for i, f in new_pos.items():
            if f < 0:
                _fail(f"{chd['param']}: ripple maps keyframe "
                      f"'{keys[i].get('id')}' to frame {f} (< 0)")
        displaced = _place(chd, new_pos, affected, replace)
        eff: dict[str, Any] = {"channel_id": chd["id"],
                               "param": chd["param"],
                               "action": "ripple_keys",
                               "delta": delta,
                               "moved_keys": len(affected),
                               "selected_keys": len(idx),
                               "subsequent_keys": len(affected) - len(idx),
                               "retained_keys": len(retained),
                               "displaced_key_ids": displaced,
                               "boundary_segments": _segs_of(
                                   chd, sorted(affected))}
        _final(chd, eff, pre, [])
        effects.append(eff)
    return effects


def _paste(state: dict, clip, tl_fps: Fraction, o: dict) -> dict:
    replace = o.get("replace", False)
    rounding = o.get("rounding", "exact")
    mapping = {m["source_param"]: m["target_param"]
               for m in o.get("map", [])}
    effects: list[dict] = []
    for src in o["data"]["channels"]:
        tp = mapping.get(src["param"], src["param"])
        chd = _find_channel(state, tp, None)
        if chd is not None and chd["time_domain"] not in (
                "clip_local", "source_content"):
            _fail(f"target channel '{tp}' uses reserved time domain "
                  f"'{chd['time_domain']}' — paste refused")
        # Rate conversion: source-domain fps → target-domain fps.
        src_fps = src["fps"]
        tgt_dom = (chd["time_domain"] if chd is not None
                   else src["time_domain"])
        tgt_fps = (tl_fps if tgt_dom == "clip_local"
                   else Fraction(clip.src_fps_num, clip.src_fps_den))
        rate = tgt_fps / src_fps
        if chd is None:
            chd = {"id": None, "param": tp, "time_domain": tgt_dom,
                   "enabled": True, "static_value": None,
                   "origin_tl_frames": 0, "keys": []}
            state["channels"].append(chd)
            state["channels"].sort(key=lambda c: c["param"])
        eff: dict[str, Any] = {"channel_id": chd["id"], "param": tp}
        notes: list[str] = []
        base = _resolve_frame(
            clip, tl_fps, chd, o["at_frame"], o.get("frame_domain"))
        new_keys: list[dict] = []
        displaced: list[str] = []
        rounded: list[dict] = []
        for kd in src["keys"]:
            dt = kd["dt"] * rate
            if dt.denominator != 1:
                if rounding == "exact":
                    _fail(f"{tp}: source offset {kd['dt']} maps to "
                          f"non-integral {float(dt)} {tgt_dom} frames "
                          f"(rate {float(rate)}) — ambiguous timing "
                          "refused; pass rounding='round' to adopt "
                          "the reviewed nearest-frame placement")
                r = int(dt + Fraction(1, 2))
                rounded.append({"dt": kd["dt"], "exact": float(dt),
                                "placed": r})
                dt = Fraction(r)
            f = base + int(dt)
            occupant = next((k for k in chd["keys"] if k["frame"] == f),
                            None)
            if occupant is not None:
                if not replace:
                    _fail(f"{tp}: paste collision at {tgt_dom} frame "
                          f"{f} — pass replace=true to displace "
                          f"'{occupant.get('id')}'")
                chd["keys"].remove(occupant)
                displaced.append(occupant.get("id"))
            if any(k["frame"] == f for k in new_keys):
                _fail(f"{tp}: pasted keys collide at {tgt_dom} frame "
                      f"{f}")
            key: dict[str, Any] = {"frame": f, "value": kd["value"],
                                   "interp": kd["interp"]}
            if "curve" in kd:
                key["curve"] = copy.deepcopy(kd["curve"])
            new_keys.append(key)
        chd["keys"].extend(new_keys)
        chd["keys"].sort(key=lambda k: k["frame"])
        if rounded:
            eff["rounding"] = rounded
        if tgt_dom != src["time_domain"]:
            notes.append(f"time domain converted {src['time_domain']}"
                         f" → {tgt_dom} at rate {float(rate)}")
        elif rate != 1:
            notes.append(f"rate conversion {float(rate)} applied "
                         "(differing fps)")
        eff.update(action="paste_keys", pasted_keys=len(new_keys),
                   provisional_key=True,
                   channel_created=eff["channel_id"] is None,
                   displaced_key_ids=displaced)
        _validate_staged_channel(chd)
        if notes:
            eff["notes"] = notes
        effects.append(eff)
    return effects


# ---------- placement (simultaneous arrangement) ----------------------

def _place(chd: dict, new_pos: dict[int, int], affected: set[int],
           replace: bool) -> list[str]:
    """Apply the computed final positions atomically: every affected
    key moves at once; collisions are judged on the FINAL state —
    never on an intermediate sequential arrangement."""
    keys = chd["keys"]
    seen: dict[int, int] = {}
    for i, f in new_pos.items():
        if f < 0:
            _fail(f"{chd['param']}: mapped frame {f} is negative")
        if f in seen:
            _fail(f"{chd['param']}: transform maps two selected keys "
                  f"('{keys[seen[f]].get('id')}' and "
                  f"'{keys[i].get('id')}') to frame {f}")
        seen[f] = i
    displaced: list[str] = []
    for f in seen:
        occupant = next((j for j, k in enumerate(keys)
                         if j not in affected and k["frame"] == f),
                        None)
        if occupant is not None:
            if not replace:
                _fail(f"{chd['param']}: collision at channel frame "
                      f"{f} — keyframe '{keys[occupant].get('id')}' "
                      "occupies it; pass replace=true to displace")
            displaced.append(keys[occupant].get("id"))
    for i, f in new_pos.items():
        keys[i]["frame"] = f
    if displaced:
        moved = {keys[i].get("id") for i in new_pos}
        chd["keys"] = keys = [k for k in keys
                              if k.get("id") in moved
                              or k["frame"] not in seen]
    keys.sort(key=lambda k: k["frame"])
    return displaced


# ---------- dispatch ---------------------------------------------------

_FAMILY = {"scale": _scale, "reverse": _reverse, "stagger": _stagger,
           "distribute": _distribute, "ripple": _ripple,
           "paste": _paste}


def apply(state: dict, clip, tl_fps: Fraction, o: dict) -> dict:
    """Apply one normalized anim.transform op to the staged persisted
    state; return its structured effect."""
    targets = _FAMILY[o["family"]](state, clip, tl_fps, o)
    return {"op": "anim.transform", "clip_id": clip.id,
            "family": o["family"], "action": "transform",
            "targets": targets,
            **({"replace": True} if o.get("replace") else {})}
