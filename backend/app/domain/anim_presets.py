"""AVEP-2-I4 — reusable animation presets: one authoritative contract,
one immutable built-in registry, one shared application planner.

A preset is a versioned template (``atomic-anim-preset/v1``): a
declared duration plus per-channel key sets whose ``dt`` offsets are
template frames measured from a shared u=0 origin. Values are either
literals or bound to a declared numeric parameter (``value_param``) —
the declared ``params`` schema is the preset's typed, ranged,
defaulted public parameter surface.

APPLICATION is a pure compile step: the template × the request's
{duration, intensity, direction, params, placement, map, exclude}
produces a versioned ``atomic-anim-keys/v1`` clipboard payload whose
keys are already integer target-domain (clip_local display / timeline)
frames — then the identical I3 paste-family machinery stages it
(fps-rate conversion, collision/refuse-or-replace, channel creation,
derived-tangent reporting). One op = one clip; multi-clip application
rides the existing bounded anim.batch.

Mathematics: normalized template offset u = dt/duration maps to
target frame at_frame + u·D (Fraction-exact; non-integral placements
refuse under rounding='exact' or adopt disclosed nearest-frame under
'round'). Intensity applies the declared affine toward the parameter
default: v' = def + (v − def)·i. Tangent slopes transform by the
actual value/time mapping: s' = s·i/k with k = D/duration —
normalized weights are affine-stable and transfer verbatim. Reversal
(direction='reverse') reuses the qualified I3 semantics verbatim:
dt ↦ duration − dt, sides exchange, slopes negate, interp ownership
transfers to the reversed leaving key, and hold segments REFUSE —
never approximated.

Built-ins live in code (immutable, revision = PRESET_VERSION); user
definitions live in ``anim_presets`` rows (project scope → project_id,
shared scope → NULL project_id). No second evaluator, no parallel
animation persistence — presets compile to canonical keys only.
"""
from __future__ import annotations

import copy
import json
import math
from fractions import Fraction
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AnimPreset, TimelineClip, new_id, utcnow
from app.domain import animation as A
from app.domain.anim_store import (
    _fail,
    _op_bool,
    _op_curve,
    _op_frame_domain,
    _op_int,
    _op_interp,
    _op_str,
)
from app.domain.anim_transform import TRANSFORM_MAX_KEYS

PRESET_VERSION = 1
PRESET_FORMAT = "atomic-anim-preset/v1"
USER_SCOPES = ("project", "shared")
DIRECTIONS = ("forward", "reverse")
# Preset templates address the clip-local (displayed) domain — relative
# timing independent of clip placement, per the directive. Application
# MAY write through the I3 paste conversion onto a source_content
# channel (rational rate + explicit quantization), which is governed
# downstream — the TEMPLATE domain itself stays clip_local only.
TEMPLATE_DOMAIN = "clip_local"
MAX_DECLARED_PARAMS = 16
MAX_DURATION_FRAMES = 1 << 20
MAX_NAME = 120
MAX_CATEGORY = 40
MAX_DESCRIPTION = 2000
MAX_PRESETS_PER_PROJECT = 256
INTENSITY_MIN, INTENSITY_MAX = 0.0, 4.0


# ---------- contract validation --------------------------------------

def _template_key(raw: Any, i: int, param: str,
                  declared: dict[str, dict]) -> dict:
    if not isinstance(raw, dict):
        _fail(f"channel '{param}' key {i} must be an object")
    extra = set(raw) - {"dt", "value", "value_param", "interp", "curve"}
    if extra:
        _fail(f"channel '{param}' key {i}: unknown field(s) "
              + ", ".join(sorted(extra)))
    dt = _op_int(raw.get("dt"), f"channel '{param}' key {i} dt",
                 0, 1 << 30)
    has_val = raw.get("value") is not None
    has_vp = raw.get("value_param") is not None
    if has_val == has_vp:
        _fail(f"channel '{param}' key {i}: exactly one of 'value' or "
              "'value_param' is required")
    out: dict[str, Any] = {"dt": dt, "interp": _op_interp(
        raw.get("interp", "linear"),
        f"channel '{param}' key {i} interp")}
    if has_val:
        try:
            out["value"] = A.validate_params({param: raw["value"]})[param]
        except A.AnimError as exc:
            _fail(f"channel '{param}' key {i}: {exc}")
    else:
        vp = _op_str(raw["value_param"],
                     f"channel '{param}' key {i} value_param")
        if vp not in declared:
            _fail(f"channel '{param}' key {i}: value_param '{vp}' is "
                  "not a declared preset parameter")
        out["value_param"] = vp
    if raw.get("curve") is not None:
        out["curve"] = _op_curve(
            raw["curve"], f"channel '{param}' key {i} curve")
    return out


def _declared_params(raw: Any) -> dict[str, dict]:
    if raw is None:
        return {}
    if not isinstance(raw, list):
        _fail("params must be a list")
    if len(raw) > MAX_DECLARED_PARAMS:
        _fail(f"at most {MAX_DECLARED_PARAMS} declared parameters")
    out: dict[str, dict] = {}
    for i, p in enumerate(raw):
        if not isinstance(p, dict):
            _fail(f"param {i} must be an object")
        extra = set(p) - {"name", "type", "default", "minimum",
                          "maximum", "label", "semantic"}
        if extra:
            _fail(f"param {i}: unknown field(s) "
                  + ", ".join(sorted(extra)))
        name = _op_str(p.get("name"), f"param {i} name")
        if len(name) > 40:
            _fail(f"param '{name}': name must be ≤ 40 characters")
        if name in out:
            _fail(f"duplicate declared parameter '{name}'")
        ptype = p.get("type", "number")
        if ptype != "number":
            _fail(f"param '{name}': type '{ptype}' is not supported "
                  "(v1 declares numeric parameters only)")
        for f_ in ("default", "minimum", "maximum"):
            v = p.get(f_)
            if v is not None and (isinstance(v, bool)
                                  or not isinstance(v, (int, float))
                                  or not math.isfinite(float(v))):
                _fail(f"param '{name}': {f_} must be a finite number")
        spec: dict[str, Any] = {"name": name, "type": "number"}
        for f_ in ("default", "minimum", "maximum"):
            if p.get(f_) is not None:
                spec[f_] = float(p[f_])
        if "default" not in spec:
            _fail(f"param '{name}': a default is required")
        if ("minimum" in spec and "maximum" in spec
                and spec["minimum"] > spec["maximum"]):
            _fail(f"param '{name}': minimum exceeds maximum")
        if "minimum" in spec and spec["default"] < spec["minimum"]:
            _fail(f"param '{name}': default is below its minimum")
        if "maximum" in spec and spec["default"] > spec["maximum"]:
            _fail(f"param '{name}': default is above its maximum")
        if p.get("label") is not None:
            spec["label"] = _op_str(p["label"],
                                    f"param '{name}' label")[:80]
        if p.get("semantic") is not None:
            spec["semantic"] = _op_str(
                p["semantic"], f"param '{name}' semantic")[:200]
        out[name] = spec
    return out


def validate_template(raw: Any) -> dict[str, Any]:
    """Validate + normalize an ``atomic-anim-preset/v1`` template —
    the {duration, channels, params, compatibility} body shared by
    built-ins, stored rows and create payloads."""
    if not isinstance(raw, dict):
        _fail("preset template must be an object")
    extra = set(raw) - {"duration", "channels", "params",
                        "compatibility"}
    if extra:
        _fail("template: unknown field(s) " + ", ".join(sorted(extra)))
    dur = raw.get("duration")
    if not isinstance(dur, dict):
        _fail("template.duration must be an object")
    extra = set(dur) - {"frames", "fps_num", "fps_den"}
    if extra:
        _fail("template.duration: unknown field(s) "
              + ", ".join(sorted(extra)))
    frames = _op_int(dur.get("frames"), "template.duration.frames",
                     1, MAX_DURATION_FRAMES)
    fps_num = _op_int(dur.get("fps_num", 24), "template.fps_num",
                      1, 1 << 30)
    fps_den = _op_int(dur.get("fps_den", 1), "template.fps_den",
                      1, 1 << 30)
    declared = _declared_params(raw.get("params"))
    chans = raw.get("channels")
    if not isinstance(chans, list) or not chans:
        _fail("template.channels must be a non-empty list")
    if len(chans) > len(A.PARAMS):
        _fail(f"at most {len(A.PARAMS)} channels per preset")
    out_channels: list[dict] = []
    seen: set[str] = set()
    total_keys = 0
    for i, cd in enumerate(chans):
        if not isinstance(cd, dict):
            _fail(f"channel {i} must be an object")
        extra = set(cd) - {"param", "time_domain", "keys"}
        if extra:
            _fail(f"channel {i}: unknown field(s) "
                  + ", ".join(sorted(extra)))
        param = _op_str(cd.get("param"), f"channel {i} param")
        if param not in A.PARAMS:
            _fail(f"channel {i}: unknown parameter '{param}'")
        if param in seen:
            _fail(f"channel '{param}' appears twice — one channel "
                  "per parameter per preset")
        seen.add(param)
        dom = cd.get("time_domain", TEMPLATE_DOMAIN)
        if dom != TEMPLATE_DOMAIN:
            _fail(f"channel '{param}': preset templates use the "
                  f"'{TEMPLATE_DOMAIN}' domain only ('{dom}' is a "
                  "persisted-state domain, not a template domain)")
        keys = cd.get("keys")
        if not isinstance(keys, list) or not keys:
            _fail(f"channel '{param}': keys must be a non-empty list")
        oks = []
        prev = -1
        for j, kd in enumerate(keys):
            ok = _template_key(kd, j, param, declared)
            if ok["dt"] <= prev:
                _fail(f"channel '{param}': key dt must be strictly "
                      "increasing")
            if ok["dt"] > frames:
                _fail(f"channel '{param}' key {j}: dt {ok['dt']} "
                      f"exceeds the declared duration {frames}")
            prev = ok["dt"]
            oks.append(ok)
        total_keys += len(oks)
        out_channels.append({"param": param, "keys": oks})
    if total_keys > TRANSFORM_MAX_KEYS:
        _fail(f"at most {TRANSFORM_MAX_KEYS} template keys per "
              f"preset (got {total_keys})")
    compat = raw.get("compatibility")
    ocompat: dict[str, Any] = {}
    if compat is not None:
        if not isinstance(compat, dict):
            _fail("template.compatibility must be an object")
        extra = set(compat) - {"export_compatible", "notes"}
        if extra:
            _fail("template.compatibility: unknown field(s) "
                  + ", ".join(sorted(extra)))
        if compat.get("export_compatible") is not None:
            ocompat["export_compatible"] = _op_bool(
                compat["export_compatible"], "export_compatible")
        if compat.get("notes") is not None:
            ocompat["notes"] = _op_str(
                compat["notes"], "compatibility.notes")[:500]
    # Derived honesty flag: a template containing any custom-bezier
    # segment renders through the AVEP-2-I5 evaluated-frame export path
    # — export-compatible under capability admission (bounded evaluated
    # frames); kept visible so callers can disclose the curve class.
    if any(k["interp"] == "bezier" for c in out_channels
           for k in c["keys"]):
        ocompat.setdefault(
            "notes", "contains custom Bézier segments — advanced-curve "
                     "variant rendered by the evaluated-frame export "
                     "path (bounded admission)")
    ocompat.setdefault("export_compatible", True)
    return {"duration": {"frames": frames, "fps_num": fps_num,
                         "fps_den": fps_den},
            "channels": out_channels,
            "params": [declared[n] for n in sorted(declared)],
            "compatibility": ocompat}


# ---------- immutable built-in registry -------------------------------

def _bk(dt: int, value: float | None = None, *,
        vp: str | None = None,
        interp: str = "ease_in_out",
        curve: dict | None = None) -> dict:
    d: dict[str, Any] = {"dt": dt, "interp": interp}
    if vp is not None:
        d["value_param"] = vp
    else:
        d["value"] = value
    if curve is not None:
        d["curve"] = curve
    return d


def _bp(name: str, default: float, minimum: float | None = None,
        maximum: float | None = None, semantic: str = "") -> dict:
    p: dict[str, Any] = {"name": name, "type": "number",
                         "default": default}
    if minimum is not None:
        p["minimum"] = minimum
    if maximum is not None:
        p["maximum"] = maximum
    if semantic:
        p["semantic"] = semantic
    return p


def _builtin(slug: str, name: str, category: str, description: str,
             dur_frames: int, channels: list[dict],
             params: list[dict] | None = None) -> dict:
    return {"id": f"builtin.{slug}", "revision": PRESET_VERSION,
            "schema_version": PRESET_VERSION, "scope": "builtin",
            "name": name, "description": description,
            "category": category,
            "template": {"duration": {"frames": dur_frames,
                                      "fps_num": 24, "fps_den": 1},
                         "channels": channels,
                         "params": params or []},
            "provenance": {"source": "builtin"},
            "favorite": False}


_CH = lambda param, keys: {"param": param, "keys": keys}

BUILTINS: tuple[dict, ...] = (
    _builtin("fade-in", "Fade In", "fade",
             "Opacity rises from 0% to full — a clean entrance. "
             "Adjust 'from_opacity'/'to_opacity' for partial fades.",
             24, [_CH("opacity", [_bk(0, vp="from_opacity"),
                                 _bk(24, vp="to_opacity")])],
             [_bp("from_opacity", 0.0, 0.0, 1.0,
                  "absolute opacity at the start"),
              _bp("to_opacity", 1.0, 0.0, 1.0,
                  "absolute opacity at the end")]),
    _builtin("fade-out", "Fade Out", "fade",
             "Opacity eases down to 0% — a clean exit. "
             "Adjust 'from_opacity'/'to_opacity' for partial fades.",
             24, [_CH("opacity", [_bk(0, vp="from_opacity"),
                                 _bk(24, vp="to_opacity")])],
             [_bp("from_opacity", 1.0, 0.0, 1.0),
              _bp("to_opacity", 0.0, 0.0, 1.0)]),
    _builtin("slide-in-left", "Slide In From Left", "slide",
             "Position glides from 'distance' px to the left of its "
             "rest spot onto 0 — an offset, not an off-screen promise.",
             24, [_CH("pos_x", [_bk(0, vp="distance"), _bk(24, 0)])],
             [_bp("distance", -160.0, -4000.0, 4000.0,
                  "starting pos_x offset in fitted px")]),
    _builtin("slide-in-right", "Slide In From Right", "slide",
             "Position glides from 'distance' px to the right of its "
             "rest spot onto 0.",
             24, [_CH("pos_x", [_bk(0, vp="distance"), _bk(24, 0)])],
             [_bp("distance", 160.0, -4000.0, 4000.0)]),
    _builtin("slide-out-left", "Slide Out To Left", "slide",
             "Position glides from rest to 'distance' px to the left "
             "— the clip exits stage-left.",
             24, [_CH("pos_x", [_bk(0, 0), _bk(24, vp="distance")])],
             [_bp("distance", -160.0, -4000.0, 4000.0)]),
    _builtin("slide-out-right", "Slide Out To Right", "slide",
             "Position glides from rest to 'distance' px to the right.",
             24, [_CH("pos_x", [_bk(0, 0), _bk(24, vp="distance")])],
             [_bp("distance", 160.0, -4000.0, 4000.0)]),
    _builtin("cinematic-push-in", "Cinematic Push In", "cinematic",
             "Scale grows from 'from_scale' to 1 while opacity rises "
             "from 0 — a camera-like settle-in, built from transform "
             "channels only (no camera simulation).",
             32, [_CH("scale_x", [_bk(0, vp="from_scale"), _bk(32, 1)]),
                  _CH("scale_y", [_bk(0, vp="from_scale"), _bk(32, 1)]),
                  _CH("opacity", [_bk(0, 0), _bk(32, 1)])],
             [_bp("from_scale", 0.8, 0.05, 4.0,
                  "starting scale multiplier")]),
    _builtin("cinematic-pull-back", "Cinematic Pull Back", "cinematic",
             "Scale shrinks from 'from_scale' (slightly wide) to 1 "
             "while opacity rises — a camera-like pull-back reveal "
             "built from transform channels only.",
             32, [_CH("scale_x", [_bk(0, vp="from_scale"), _bk(32, 1)]),
                  _CH("scale_y", [_bk(0, vp="from_scale"), _bk(32, 1)]),
                  _CH("opacity", [_bk(0, 0.35), _bk(32, 1)])],
             [_bp("from_scale", 1.15, 1.0, 4.0,
                  "starting scale multiplier")]),
    _builtin("rotation-reveal", "Rotation Reveal", "reveal",
             "Rotates from 'from_deg' to 0 while opacity rises — a "
             "turned-in reveal, not a spin.",
             24, [_CH("rotation_deg", [_bk(0, vp="from_deg"),
                                      _bk(24, 0)]),
                  _CH("opacity", [_bk(0, 0), _bk(24, 1)])],
             [_bp("from_deg", -15.0, -360.0, 360.0,
                  "starting rotation in degrees")]),
    _builtin("scale-reveal", "Scale Reveal", "reveal",
             "Scale grows from 'from_scale' to 1 while opacity rises — "
             "a gentle materialize.",
             24, [_CH("scale_x", [_bk(0, vp="from_scale"), _bk(24, 1)]),
                  _CH("scale_y", [_bk(0, vp="from_scale"), _bk(24, 1)]),
                  _CH("opacity", [_bk(0, 0), _bk(24, 1)])],
             [_bp("from_scale", 0.5, 0.05, 4.0)]),
    _builtin("slide-and-settle", "Slide And Settle", "slide",
             "Slides from 'distance' px, overshoots by 'overshoot' px, "
             "then settles onto 0 — a two-beat arrival.",
             30, [_CH("pos_x", [_bk(0, vp="distance"),
                               _bk(25, vp="overshoot"), _bk(30, 0)])],
             [_bp("distance", -120.0, -4000.0, 4000.0),
              _bp("overshoot", 8.0, -500.0, 500.0,
                  "settle overshoot in px before rest")]),
    _builtin("subtle-bounce", "Subtle Bounce", "motion",
             "Scale pops from 'from_scale' past 'peak' then rests at "
             "1 — a soft elastic land, no physics simulation.",
             26, [_CH("scale_x", [_bk(0, vp="from_scale"),
                                 _bk(20, vp="peak"), _bk(26, 1)]),
                  _CH("scale_y", [_bk(0, vp="from_scale"),
                                 _bk(20, vp="peak"), _bk(26, 1)])],
             [_bp("from_scale", 0.6, 0.05, 4.0),
              _bp("peak", 1.06, 1.0, 4.0,
                  "overshoot peak multiplier")]),
    _builtin("smooth-entrance", "Smooth Entrance", "combined",
             "Combined entrance: position rises 'distance' px, scale "
             "grows 0.9→1 and opacity rises 0→1 — one coordinated "
             "three-channel move.",
             28, [_CH("pos_y", [_bk(0, vp="distance"), _bk(28, 0)]),
                  _CH("scale_x", [_bk(0, 0.9), _bk(28, 1)]),
                  _CH("scale_y", [_bk(0, 0.9), _bk(28, 1)]),
                  _CH("opacity", [_bk(0, 0), _bk(28, 1)])],
             [_bp("distance", 60.0, -4000.0, 4000.0)]),
    _builtin("smooth-exit", "Smooth Exit", "combined",
             "Combined exit: position drifts 'distance' px, scale "
             "eases 1→0.92 and opacity falls 1→0.",
             28, [_CH("pos_y", [_bk(0, 0), _bk(28, vp="distance")]),
                  _CH("scale_x", [_bk(0, 1), _bk(28, 0.92)]),
                  _CH("scale_y", [_bk(0, 1), _bk(28, 0.92)]),
                  _CH("opacity", [_bk(0, 1), _bk(28, 0)])],
             [_bp("distance", -60.0, -4000.0, 4000.0)]),
    # Advanced-curve variant — custom Bézier segment: rendered by the
    # AVEP-2-I5 evaluated-frame export path (bounded admission).
    _builtin("subtle-bounce-adv", "Subtle Bounce (Bézier)", "motion",
             "The subtle bounce with authored Bézier easing — "
             "advanced-curve variant rendered by the evaluated-frame "
             "export path.",
             26, [_CH("scale_x", [_bk(0, vp="from_scale",
                                     interp="bezier",
                                     curve={"out": {"mode": "manual",
                                                    "s": 0.08,
                                                    "w": 0.4}}),
                                 _bk(20, vp="peak", interp="bezier",
                                     curve={"in": {"mode": "manual",
                                                   "s": -0.03,
                                                   "w": 0.35}}),
                                 _bk(26, 1)]),
                  _CH("scale_y", [_bk(0, vp="from_scale",
                                     interp="bezier",
                                     curve={"out": {"mode": "manual",
                                                    "s": 0.08,
                                                    "w": 0.4}}),
                                 _bk(20, vp="peak", interp="bezier",
                                     curve={"in": {"mode": "manual",
                                                   "s": -0.03,
                                                   "w": 0.35}}),
                                 _bk(26, 1)])],
             [_bp("from_scale", 0.6, 0.05, 4.0),
              _bp("peak", 1.06, 1.0, 4.0)]),
)

BUILTIN_BY_ID: dict[str, dict] = {}
for _b in BUILTINS:
    _b["template"] = validate_template(_b["template"])
    BUILTIN_BY_ID[_b["id"]] = _b


# ---------- row helpers -----------------------------------------------

def _row_definition(row: AnimPreset) -> dict[str, Any]:
    return {"id": row.id, "revision": row.revision,
            "schema_version": row.schema_version, "scope": row.scope,
            "name": row.name, "description": row.description,
            "category": row.category,
            "template": validate_template(json.loads(row.template_json)),
            "provenance": json.loads(row.provenance_json or "{}"),
            "favorite": bool(row.favorite)}


def _user_row(session: Session, project_id: str, preset_id: str
              ) -> AnimPreset | None:
    return session.execute(
        select(AnimPreset).where(
            AnimPreset.id == preset_id,
            (AnimPreset.project_id == project_id)
            | AnimPreset.project_id.is_(None))).scalar_one_or_none()


def get_preset(session: Session, project_id: str, preset_id: str
               ) -> dict[str, Any]:
    """Resolve a preset identity to its current definition: built-in
    registry entry, project row or shared row."""
    b = BUILTIN_BY_ID.get(preset_id)
    if b is not None:
        return b
    row = _user_row(session, project_id, preset_id)
    if row is None:
        raise KeyError(preset_id)
    return _row_definition(row)


def _builtin_favorites(project) -> list[str]:
    settings = project.settings_json or {}
    favs = settings.get("anim_preset_favorites")
    return [f for f in favs if isinstance(f, str)] \
        if isinstance(favs, list) else []


def list_presets(session: Session, project, *, q: str | None = None,
                 category: str | None = None, scope: str | None = None,
                 favorite: bool | None = None, limit: int = 100,
                 offset: int = 0) -> dict[str, Any]:
    """Deterministic bounded library listing: built-ins (code
    registry) + project + shared rows, ordered favorite-first then
    name then id. ``total`` reports the unbounded filtered count so a
    UI can page honestly."""
    fav_builtin = set(_builtin_favorites(project))
    rows = session.execute(
        select(AnimPreset).where(
            (AnimPreset.project_id == project.id)
            | AnimPreset.project_id.is_(None))
    ).scalars().all()
    items: list[dict] = []
    for b in BUILTINS:
        d = dict(b)
        d["favorite"] = d["id"] in fav_builtin
        items.append(d)
    items += [_row_definition(r) for r in rows]

    ql = (q or "").strip().lower()
    def keep(d: dict) -> bool:
        if scope and d["scope"] != scope:
            return False
        if category and d["category"] != category:
            return False
        if favorite is not None and bool(d["favorite"]) != favorite:
            return False
        return not (ql
                    and ql not in d["name"].lower()
                    and ql not in d["description"].lower()
                    and ql not in d["category"].lower())

    items = [d for d in items if keep(d)]
    items.sort(key=lambda d: (not d["favorite"],
                              d["name"].lower(), d["id"]))
    total = len(items)
    items = items[offset:offset + limit]
    return {"items": items, "total": total,
            "categories": sorted({d["category"] for d in BUILTINS}
                                 | {r.category for r in rows})}


# ---------- capture ---------------------------------------------------

def capture_template(session: Session, project_id: str,
                     capture: dict) -> tuple[dict, dict]:
    """Build a preset template from explicitly selected canonical clip
    animation. Returns (template, provenance). The source animation is
    read-only — capture never mutates it."""
    if not isinstance(capture, dict):
        _fail("capture must be an object")
    extra = set(capture) - {"clip_id", "channel_ids", "key_ids"}
    if extra:
        _fail("capture: unknown field(s) " + ", ".join(sorted(extra)))
    clip_id = _op_str(capture.get("clip_id"), "capture.clip_id")
    clip = session.get(TimelineClip, clip_id)
    if clip is None or clip.project_id != project_id:
        _fail(f"clip '{clip_id}' not found in this project")
    channel_ids = capture.get("channel_ids")
    if channel_ids is not None:
        if not isinstance(channel_ids, list) or not channel_ids:
            _fail("capture.channel_ids must be a non-empty list")
        channel_ids = [_op_str(c, "capture channel id")
                       for c in channel_ids]
        if len(set(channel_ids)) != len(channel_ids):
            _fail("capture.channel_ids contains duplicates")
    key_ids = capture.get("key_ids")
    if key_ids is not None:
        if not isinstance(key_ids, list) or not key_ids:
            _fail("capture.key_ids must be a non-empty list")
        key_ids = [_op_str(k, "capture key id") for k in key_ids]
        if len(set(key_ids)) != len(key_ids):
            _fail("capture.key_ids contains duplicates")

    from app.domain import anim_store
    state = anim_store.clip_anim_state(session, clip.id)
    rows = state["channels"]
    if not rows:
        _fail(f"clip '{clip_id}' has no animation channels to capture")
    chosen = []
    for chd in rows:
        if channel_ids is not None and chd["id"] not in channel_ids:
            continue
        if chd["time_domain"] != TEMPLATE_DOMAIN:
            if channel_ids is not None:
                _fail(f"channel '{chd['id']}' uses domain "
                      f"'{chd['time_domain']}' — preset capture "
                      "supports clip_local channels only")
            continue
        keys = chd["keys"]
        if key_ids is not None:
            keys = [k for k in keys if k.get("id") in key_ids]
        if keys:
            chosen.append({"param": chd["param"],
                           "channel_id": chd["id"], "keys": keys})
    if channel_ids is not None:
        missing = set(channel_ids) - {c["channel_id"] for c in chosen}
        if missing:
            _fail("channel(s) not capturable on this clip: "
                  + ", ".join(sorted(missing))
                  + " (missing, empty selection or unsupported domain)")
    if not chosen:
        _fail("capture selection is empty — choose channels and/or "
              "keys that exist on the clip")
    base = min(k["frame"] for c in chosen for k in c["keys"])
    span = max(k["frame"] for c in chosen for k in c["keys"]) - base
    out_ch = []
    for c in chosen:
        out_ch.append({"param": c["param"], "keys": [
            {"dt": k["frame"] - base, "value": k["value"],
             "interp": k.get("interp", "linear"),
             **({"curve": copy.deepcopy(k["curve"])}
                if k.get("curve") else {})}
            for k in c["keys"]]})
    template = validate_template({
        "duration": {"frames": max(span, 1), "fps_num": 24,
                     "fps_den": 1},
        "channels": out_ch})
    provenance = {"source": "capture", "clip_id": clip.id,
                  "channel_ids": [c["channel_id"] for c in chosen],
                  "key_ids": [k.get("id") for c in chosen
                              for k in c["keys"]],
                  "captured_at": utcnow().isoformat()}
    return template, provenance


# ---------- application planning ---------------------------------------

def _resolve_declared(definition: dict, supplied: dict | None
                      ) -> dict[str, float]:
    """Type/range/default resolution for declared preset params."""
    declared = {p["name"]: p for p in definition["template"]["params"]}
    values: dict[str, float] = {}
    if supplied is not None:
        if not isinstance(supplied, dict):
            _fail("params must be an object")
        for name, v in supplied.items():
            spec = declared.get(name)
            if spec is None:
                _fail(f"unknown preset parameter '{name}'")
            if isinstance(v, bool) or not isinstance(v, (int, float)) \
                    or not math.isfinite(float(v)):
                _fail(f"param '{name}' must be a finite number")
            f = float(v)
            if "minimum" in spec and f < spec["minimum"]:
                _fail(f"param '{name}' = {f} is below its minimum "
                      f"{spec['minimum']}")
            if "maximum" in spec and f > spec["maximum"]:
                _fail(f"param '{name}' = {f} is above its maximum "
                      f"{spec['maximum']}")
            values[name] = f
    for name, spec in declared.items():
        values.setdefault(name, spec["default"])
    return values


def _reverse_template_keys(keys: list[dict], dur: int,
                           param: str) -> list[dict]:
    """Qualified I3 reversal semantics on a template key list:
    dt ↦ dur − dt; sides exchange, manual/unified slopes negate,
    weights transfer; the reversed leaving key inherits the NEXT
    template key's interp (boundary takes the last's verbatim);
    internal hold segments refuse — never approximated."""
    n = len(keys)
    for j in range(n - 1):
        if keys[j].get("interp", "linear") == "hold":
            _fail(f"template channel '{param}': segment {keys[j]['dt']}"
                  f"→{keys[j + 1]['dt']} is 'hold' — an exact reversed "
                  "hold is not representable in the canonical "
                  "contract; direction='reverse' is refused for this "
                  "preset")
    out: list[dict] = []
    for rank, k in enumerate(reversed(keys)):
        asc = n - 1 - rank  # the key's ascending index pre-reversal
        nk: dict[str, Any] = {"dt": dur - k["dt"],
                              "interp": (keys[-1].get("interp", "linear")
                                         if asc == 0 else
                                         keys[asc - 1].get(
                                             "interp", "linear"))}
        if k.get("value_param") is not None:
            nk["value_param"] = k["value_param"]
        else:
            nk["value"] = k["value"]
        cur = k.get("curve")
        if isinstance(cur, dict):
            newc: dict[str, Any] = {}
            si, so = cur.get("in"), cur.get("out")
            if isinstance(so, dict):
                newc["in"] = {"mode": so.get("mode", "auto"),
                              **({"s": -so["s"], "w": so["w"]}
                                 if so.get("mode") in ("manual",
                                                       "unified")
                                 else {})}
            if isinstance(si, dict):
                newc["out"] = {"mode": si.get("mode", "auto"),
                               **({"s": -si["s"], "w": si["w"]}
                                  if si.get("mode") in ("manual",
                                                        "unified")
                                  else {})}
            if newc:
                nk["curve"] = newc
        out.append(nk)
    return out


def normalize_apply(session: Session, tl, raw: Any, idx: int) -> dict:
    """Field validation + template compile for one
    ``anim.preset_apply`` op. Runs inside plan_ops — the resolved
    preset definition is pinned by ``preset_revision`` when supplied
    (a commit after a library edit refuses rather than silently
    applying a different template)."""
    if not isinstance(raw, dict):
        _fail(f"operation {idx} must be an object")
    if raw.get("op") != "anim.preset_apply":
        _fail(f"operation {idx}: expected 'anim.preset_apply'")
    extra = set(raw) - {"op", "clip_id", "preset_id", "at_frame",
                        "frame_domain", "duration", "intensity",
                        "direction", "rounding", "replace", "map",
                        "params", "exclude_params", "preset_revision"}
    if extra:
        _fail(f"operation {idx}: unknown field(s) "
              + ", ".join(sorted(extra)))
    clip_id = _op_str(raw.get("clip_id"), "clip_id")
    preset_id = _op_str(raw.get("preset_id"), "preset_id")
    try:
        definition = get_preset(session, tl.project_id, preset_id)
    except KeyError:
        _fail(f"preset '{preset_id}' not found in this project's "
              "library")
    if raw.get("preset_revision") is not None:
        want = _op_int(raw["preset_revision"], "preset_revision",
                       0, 1 << 30)
        if want != definition["revision"]:
            _fail(f"preset '{preset_id}' changed since the preview "
                  f"(revision {want} → {definition['revision']}) — "
                  "re-preview to apply the current definition")
    o: dict[str, Any] = {"op": "anim.preset_apply",
                         "clip_id": clip_id, "preset_id": preset_id,
                         "preset_name": definition["name"],
                         "preset_revision": definition["revision"],
                         "preset_scope": definition["scope"]}
    o["at_frame"] = _op_int(raw.get("at_frame"), "at_frame",
                            0, 1 << 30)
    if raw.get("frame_domain") is not None:
        fd = _op_frame_domain(raw["frame_domain"])
        if fd == "channel":
            _fail("frame_domain 'channel' is not meaningful for a "
                  "template-relative preset placement")
        o["frame_domain"] = fd
    dur = _op_int(
        raw.get("duration", definition["template"]["duration"]["frames"]),
        "duration", 1, MAX_DURATION_FRAMES)
    o["duration"] = dur
    inten = raw.get("intensity", 1.0)
    if isinstance(inten, bool) or not isinstance(inten, (int, float)) \
            or not math.isfinite(float(inten)):
        _fail("intensity must be a finite number")
    inten = float(inten)
    if not (INTENSITY_MIN < inten <= INTENSITY_MAX):
        _fail(f"intensity must be in ({INTENSITY_MIN}, "
              f"{INTENSITY_MAX}]")
    o["intensity"] = inten
    direction = raw.get("direction", "forward")
    if direction not in DIRECTIONS:
        _fail("direction must be 'forward' or 'reverse'")
    o["direction"] = direction
    if raw.get("rounding") is not None:
        if raw["rounding"] not in ("exact", "round"):
            _fail("rounding must be 'exact' or 'round'")
        o["rounding"] = raw["rounding"]
    if raw.get("replace") is not None:
        o["replace"] = _op_bool(raw["replace"], "replace")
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
            tp = _op_str(m.get("target_param", sp),
                         f"map {i} target_param")
            if tp not in A.PARAMS:
                _fail(f"map {i}: unknown target parameter '{tp}'")
            if tp != sp:
                _fail(f"map {i}: '{sp}' → '{tp}' maps across "
                      "parameters with different units — refused")
            o["map"].append({"source_param": sp, "target_param": tp})
    exclude: list[str] = []
    if raw.get("exclude_params") is not None:
        if not isinstance(raw["exclude_params"], list):
            _fail("exclude_params must be a list")
        for p_ in raw["exclude_params"]:
            p_ = _op_str(p_, "exclude param")
            if p_ not in A.PARAMS:
                _fail(f"exclude_params: unknown parameter '{p_}'")
            if p_ not in exclude:
                exclude.append(p_)
    params_used = _resolve_declared(definition, raw.get("params"))
    o["params_used"] = params_used
    o["data"], o["disclosures"] = _compile(
        definition, dur, Fraction(str(inten)), direction,
        o.get("rounding", "exact"), exclude,
        {m["source_param"]: m["target_param"]
         for m in o.get("map", [])},
        Fraction(tl.fps_num, tl.fps_den), params_used)
    return o


def _compile(definition: dict, duration: int, intensity: Fraction,
             direction: str, rounding: str, exclude: list[str],
             mapping: dict[str, str], tl_fps: Fraction,
             params_used: dict[str, float]) -> tuple[dict, list[str]]:
    """Render template × params into a versioned clipboard payload
    (integer target clip_local display frames at tl fps) plus the
    disclosure list the governed effect reports."""
    tpl = definition["template"]
    dur_t = tpl["duration"]["frames"]
    k = Fraction(duration, dur_t)          # positive time scale
    a = intensity                          # value-affine scale
    disclosures: list[str] = []
    if direction == "reverse":
        disclosures.append(
            "direction='reverse' — template timing reversed with the "
            "qualified I3 semantics (hold segments refuse)")
    if exclude:
        disclosures.append("excluded template channel(s): "
                           + ", ".join(exclude))
    rounded_entries: list[dict] = []
    out_channels: list[dict] = []
    for ch in tpl["channels"]:
        src_param = ch["param"]
        if src_param in exclude:
            continue
        tp = mapping.get(src_param, src_param)
        keys = (list(ch["keys"]) if direction == "forward"
                else _reverse_template_keys(ch["keys"], dur_t,
                                            src_param))
        oks: list[dict] = []
        for kd in keys:
            t_exact = kd["dt"] * k
            if t_exact.denominator != 1:
                if rounding == "exact":
                    _fail(f"{tp}: template offset {kd['dt']} maps to "
                          f"non-integral {float(t_exact)} target "
                          f"frames at duration {duration} — exact "
                          "integer placement is impossible; pass "
                          "rounding='round' to adopt reviewed "
                          "nearest-frame placement")
                r = int(t_exact + Fraction(1, 2))
                rounded_entries.append({"dt": kd["dt"],
                                        "exact": float(t_exact),
                                        "placed": r})
                t_int = r
            else:
                t_int = int(t_exact)
            if any(ok["dt"] == t_int for ok in oks):
                _fail(f"{tp}: two template keys collapse onto target "
                      f"offset {t_int} at duration {duration} — "
                      "increase the duration")
            def_ = A.PARAMS[tp].default
            raw_v = (params_used[kd["value_param"]]
                     if kd.get("value_param") else kd["value"])
            # Affine value map v' = def + (v − def)·a in exact
            # rationals — one float rounding at the end.
            v = float(Fraction(str(def_))
                      + (Fraction(str(raw_v)) - Fraction(str(def_)))
                      * a)
            try:
                v = A.validate_params({tp: v})[tp]
            except A.AnimError as exc:
                _fail(f"{tp}: parameter/intensity mapping produces "
                      f"{v} — {exc}")
            ok: dict[str, Any] = {"dt": t_int, "value": v,
                                  "interp": kd["interp"]}
            cur = kd.get("curve")
            if isinstance(cur, dict):
                nc: dict[str, Any] = {}
                for side in ("in", "out"):
                    sd = cur.get(side)
                    if not isinstance(sd, dict):
                        continue
                    sd2 = dict(sd)
                    if sd2.get("mode") in ("manual", "unified") \
                            and "s" in sd2:
                        sd2["s"] = float(
                            Fraction(str(sd2["s"])) * a / k)
                    nc[side] = sd2
                if nc:
                    ok["curve"] = nc
            oks.append(ok)
        out_channels.append({"param": tp,
                             "time_domain": "clip_local",
                             "fps_num": tl_fps.numerator,
                             "fps_den": tl_fps.denominator,
                             "keys": oks})
    if not out_channels:
        _fail("exclude_params removed every template channel — "
              "nothing to apply")
    if rounded_entries:
        disclosures.append(
            "rounding='round' — non-integral template offsets placed "
            "at the nearest frame (disclosed)")
    if intensity != 1:
        disclosures.append(
            f"intensity {float(a)} — values mapped affinely toward "
            "each parameter's default; tangent slopes scaled by "
            "the actual value/time ratio")
    if duration != dur_t:
        disclosures.append(
            f"duration {duration} target frames (template "
            f"{dur_t}) — time scale {float(k)}")
    bound = sorted({kd["value_param"] for c in tpl["channels"]
                    for kd in c["keys"] if kd.get("value_param")})
    if bound:
        disclosures.append("bound parameter(s) applied: "
                           + ", ".join(bound))
    data = {"version": 1, "channels": out_channels}
    return data, disclosures


def apply(state: dict, clip, tl_fps: Fraction, o: dict) -> dict:
    """Stage one normalized anim.preset_apply op — the compiled
    clipboard payload rides the identical I3 paste machinery
    (collision/refuse-or-replace, channel creation, validation and
    derived-tangent reporting), then the effect is relabeled with the
    preset provenance."""
    from app.domain import anim_transform
    inner = anim_transform.normalize({
        "op": "anim.transform", "clip_id": o["clip_id"],
        "family": "paste", "data": o["data"],
        "at_frame": o["at_frame"], "rounding": "exact",
        **({"frame_domain": o["frame_domain"]}
           if o.get("frame_domain") else {}),
        **({"map": o["map"]} if o.get("map") else {}),
        **({"replace": True} if o.get("replace") else {})}, 0)
    eff = anim_transform.apply(state, clip, tl_fps, inner)
    out: dict[str, Any] = {
        "op": "anim.preset_apply", "clip_id": clip.id,
        "action": "preset_apply",
        "preset_id": o["preset_id"], "preset_name": o["preset_name"],
        "preset_revision": o["preset_revision"],
        "preset_scope": o["preset_scope"],
        "params_used": o["params_used"],
        "duration": o["duration"], "intensity": o["intensity"],
        "direction": o["direction"],
        "disclosures": o["disclosures"],
        "targets": eff["targets"]}
    if o.get("replace"):
        out["replace"] = True
    if o["disclosures"]:
        out["notes"] = list(o["disclosures"])
    return out


# ---------- governed library mutations ---------------------------------

def _meta(payload: dict, *, require_name: bool) -> dict[str, Any]:
    """Shared field normalization for create/update."""
    out: dict[str, Any] = {}
    if require_name or payload.get("name") is not None:
        name = (payload.get("name") or "")
        if not isinstance(name, str) or not name.strip():
            _fail("preset name is required")
        if len(name.strip()) > MAX_NAME:
            _fail(f"preset name must be ≤ {MAX_NAME} characters")
        out["name"] = name.strip()
    if payload.get("description") is not None:
        d = payload["description"]
        if not isinstance(d, str) or len(d) > MAX_DESCRIPTION:
            _fail(f"description must be a string ≤ {MAX_DESCRIPTION} "
                  "characters")
        out["description"] = d
    if payload.get("category") is not None:
        c = payload["category"]
        if not isinstance(c, str) or not c.strip() \
                or len(c.strip()) > MAX_CATEGORY:
            _fail(f"category must be a non-empty string ≤ "
                  f"{MAX_CATEGORY} characters")
        out["category"] = c.strip().lower()
    return out


def create_preset(session: Session, project, payload: dict) -> dict:
    """anim.preset.create — a new user definition from an explicit
    validated template or a canonical clip-animation capture."""
    meta = _meta(payload, require_name=True)
    scope = payload.get("scope", "project")
    if scope not in USER_SCOPES:
        _fail(f"scope must be one of {', '.join(USER_SCOPES)}")
    has_tpl = payload.get("template") is not None
    has_cap = payload.get("capture") is not None
    if has_tpl == has_cap:
        _fail("exactly one of 'template' or 'capture' is required")
    if has_tpl:
        template = validate_template(payload["template"])
        provenance = {"source": "authored"}
        src = payload.get("provenance")
        if src is not None:
            if not isinstance(src, dict):
                _fail("provenance must be an object")
            if set(src) - {"source", "note"}:
                _fail("provenance: unknown field(s)")
            provenance = {"source": "authored",
                          **({"note": _op_str(src["note"],
                                              "provenance.note")[:300]}
                             if src.get("note") else {})}
    else:
        template, provenance = capture_template(
            session, project.id, payload["capture"])
    if scope == "project":
        count = session.execute(
            select(AnimPreset).where(
                AnimPreset.project_id == project.id)).scalars().all()
        if len(count) >= MAX_PRESETS_PER_PROJECT:
            _fail(f"at most {MAX_PRESETS_PER_PROJECT} project presets")
    row = AnimPreset(
        id=new_id(), project_id=(project.id if scope == "project"
                                 else None),
        scope=scope, name=meta["name"],
        description=meta.get("description", ""),
        category=meta.get("category", "general"),
        schema_version=PRESET_VERSION,
        template_json=json.dumps(template, sort_keys=True),
        provenance_json=json.dumps(provenance, sort_keys=True),
        favorite=False, revision=1)
    session.add(row)
    session.flush()
    return _row_definition(row)


def _require_user_row(session: Session, project_id: str,
                      preset_id: Any) -> AnimPreset:
    pid = _op_str(preset_id, "preset_id")
    if pid.startswith("builtin."):
        _fail(f"'{pid}' is a built-in preset — built-ins are "
              "immutable; duplicate it into your library to edit")
    row = _user_row(session, project_id, pid)
    if row is None:
        raise KeyError(pid)
    return row


def _check_revision(row: AnimPreset, payload: dict) -> None:
    rev = payload.get("revision")
    if rev is None:
        _fail("revision is required — pin the definition you "
              "reviewed")
    want = _op_int(rev, "revision", 0, 1 << 30)
    if want != row.revision:
        _fail(f"preset '{row.id}' is at revision {row.revision}, not "
              f"{want} — refresh and retry")


def update_preset(session: Session, project, payload: dict) -> dict:
    """anim.preset.update — metadata edits only (name, description,
    category). The compiled template is immutable per revision — a
    different curve is a different preset (duplicate + create)."""
    row = _require_user_row(session, project.id,
                            payload.get("preset_id"))
    _check_revision(row, payload)
    meta = _meta(payload, require_name=False)
    if not meta:
        _fail("nothing to update — supply name, description or "
              "category")
    for f_, v in meta.items():
        setattr(row, f_, v)
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    return _row_definition(row)


def favorite_preset(session: Session, project, payload: dict) -> dict:
    """anim.preset.favorite — user presets carry the flag on the row;
    built-ins are immutable, so their favorites live in per-project
    settings (a project-local preference, never a definition edit)."""
    pid = _op_str(payload.get("preset_id"), "preset_id")
    fav = _op_bool(payload.get("favorite"), "favorite")
    if pid.startswith("builtin."):
        if pid not in BUILTIN_BY_ID:
            raise KeyError(pid)
        settings = dict(project.settings_json or {})
        favs = [f for f in settings.get("anim_preset_favorites", [])
                if isinstance(f, str)]
        if fav and pid not in favs:
            favs.append(pid)
        elif not fav and pid in favs:
            favs.remove(pid)
        settings["anim_preset_favorites"] = favs
        project.settings_json = settings
        session.flush()
        d = dict(BUILTIN_BY_ID[pid])
        d["favorite"] = fav
        return d
    row = _require_user_row(session, project.id, pid)
    _check_revision(row, payload)
    row.favorite = fav
    row.revision += 1
    row.updated_at = utcnow()
    session.flush()
    return _row_definition(row)


def duplicate_preset(session: Session, project, payload: dict) -> dict:
    """anim.preset.duplicate — a fresh independent user definition.
    Duplicating a built-in is how it becomes editable; duplicating a
    user preset copies within project scope (a shared preset may be
    duplicated shared or project-scoped via ``scope``)."""
    try:
        src = get_preset(session, project.id,
                         _op_str(payload.get("preset_id"),
                                 "preset_id"))
    except KeyError:
        raise KeyError(payload.get("preset_id")) from None
    scope = payload.get("scope", "project")
    if scope not in USER_SCOPES:
        _fail(f"scope must be one of {', '.join(USER_SCOPES)}")
    name = payload.get("name")
    if name is not None and (not isinstance(name, str)
                             or not name.strip()):
        _fail("name may not be empty")
    name = (name.strip() if name else f"{src['name']} copy")[:MAX_NAME]
    row = AnimPreset(
        id=new_id(), project_id=(project.id if scope == "project"
                                 else None),
        scope=scope, name=name,
        description=src["description"], category=src["category"],
        schema_version=PRESET_VERSION,
        template_json=json.dumps(src["template"], sort_keys=True),
        provenance_json=json.dumps(
            {"source": "duplicate", "duplicated_from": src["id"]},
            sort_keys=True),
        favorite=False, revision=1)
    session.add(row)
    session.flush()
    return _row_definition(row)


def delete_preset(session: Session, project, payload: dict) -> dict:
    """anim.preset.delete — governed hard delete of a user definition.
    Built-ins cannot be deleted (immutable registry). Applied
    animation is independent — deleting the definition never alters
    committed keys."""
    row = _require_user_row(session, project.id,
                            payload.get("preset_id"))
    _check_revision(row, payload)
    out = {"id": row.id, "name": row.name, "scope": row.scope,
           "deleted": True}
    session.delete(row)
    session.flush()
    return out


def copy_project_presets(session: Session, src_project_id: str,
                         dst_project_id: str) -> int:
    """project.duplicate — clone project-scoped presets to fresh
    independent identities (shared presets are global and untouched)."""
    n = 0
    for row in session.execute(
            select(AnimPreset).where(
                AnimPreset.project_id == src_project_id)).scalars():
        prov = dict(json.loads(row.provenance_json or "{}"))
        prov["duplicated_from"] = row.id
        session.add(AnimPreset(
            id=new_id(), project_id=dst_project_id, scope="project",
            name=row.name, description=row.description,
            category=row.category,
            schema_version=row.schema_version,
            template_json=row.template_json,
            provenance_json=json.dumps(prov, sort_keys=True),
            favorite=row.favorite, revision=row.revision))
        n += 1
    return n
