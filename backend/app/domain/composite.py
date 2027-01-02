"""AVEP-4-I5 — composite/v1 canonical compositing contract.

Per-clip compositing state under ARCH-B (Unified Canonical
Compositing Architecture): the layer's blend mode, committed enabled
flag, composite-property lock and track-matte binding — nothing else.
Canonical opacity stays on the existing transform channel; committed
visibility stays on the timeline track; ordering stays on the track
position authority. This contract owns NO competing property.

State model:

* ``enabled``  — when False the entire composite state is inert: the
  clip renders through the byte-identical legacy overlay path exactly
  as if no row existed (W4I5-G08 neutral/disabled behavior).
* ``blend_mode`` — one of the eight qualified modes; ``normal`` maps
  to the existing overlay node verbatim.
* ``locked``   — committed edit protection on the composite
  properties only; render-inert by contract (W4I5-G10 — locking must
  not silently alter rendered output).
* ``matte``    — ``{"mode", "source_clip_id"}``; ``mode=none`` carries
  no source. The matte source is another clip on the SAME timeline;
  references carry no FK — an unresolvable (deleted/absent) source is
  a declared evaluation/admission state, never a referential crash.
  Self-reference, cycles, cross-project and audio-lane sources are
  refused at validation and admission.

Matte semantics (render): the source's evaluated canvas-space stream —
post its own temporal/transform/spatial/mask evaluation, PRE its own
matte application — supplies the mask. ``alpha`` uses the source alpha;
``luma`` uses its luma via the declared BT.601 conversion; ``*_inv``
negates. Outside the source's presentation window the matte is fully
transparent — the matted layer contributes nothing there.
"""
from __future__ import annotations

from typing import Any

from app.domain.timeline import TimelineError

CONTRACT_LAYER = "composite/v1"
SCHEMA_VERSION = 1

#: The eight mandatory blend modes. ``normal`` renders through the
#: legacy overlay node; the other seven render through the blend core.
BLEND_MODES = (
    "normal", "multiply", "screen", "overlay",
    "darken", "lighten", "add", "difference")

#: ffmpeg ``blend`` filter mode names (``add`` is ``addition`` there).
BLEND_TO_FFMPEG = {
    "normal": "normal",
    "multiply": "multiply",
    "screen": "screen",
    "overlay": "overlay",
    "darken": "darken",
    "lighten": "lighten",
    "add": "addition",
    "difference": "difference"}

#: Track-matte modes. ``none`` carries no source.
MATTE_MODES = ("none", "alpha", "alpha_inv", "luma", "luma_inv")

LAYER_DEFAULTS: dict = {
    "version": SCHEMA_VERSION,
    "enabled": True,
    "blend_mode": "normal",
    "locked": False,
    "matte": {"mode": "none", "source_clip_id": None},
}

MATTE_DEFAULTS = {"mode": "none", "source_clip_id": None}


class CompositeError(TimelineError):
    """Contract violation — same 422 surface as TimelineError."""


def _fail(msg: str) -> None:
    raise CompositeError(msg)


def validate_layer_state(state: dict) -> dict:
    """Validate + normalize one composite/v1 layer state. Rejects
    malformed shapes, unsupported versions/modes, nonfinite or
    cross-contract data — nothing is coerced."""
    if not isinstance(state, dict):
        _fail("composite layer state must be an object")
    if state.get("version") != SCHEMA_VERSION:
        _fail(f"unsupported composite contract version "
              f"{state.get('version')!r} — expected {SCHEMA_VERSION}")
    extra = set(state) - set(LAYER_DEFAULTS)
    if extra:
        _fail("unknown composite field(s): " + ", ".join(sorted(extra)))
    out = dict(LAYER_DEFAULTS)
    out.update(state)
    if not isinstance(out["enabled"], bool):
        _fail("enabled must be a boolean")
    if out["blend_mode"] not in BLEND_MODES:
        _fail(f"blend_mode must be one of {', '.join(BLEND_MODES)}")
    if not isinstance(out["locked"], bool):
        _fail("locked must be a boolean")
    matte = out["matte"]
    if not isinstance(matte, dict):
        _fail("matte must be an object")
    mextra = set(matte) - set(MATTE_DEFAULTS)
    if mextra:
        _fail("unknown matte field(s): " + ", ".join(sorted(mextra)))
    m = dict(MATTE_DEFAULTS)
    m.update(matte)
    if m["mode"] not in MATTE_MODES:
        _fail(f"matte.mode must be one of {', '.join(MATTE_MODES)}")
    if m["mode"] == "none":
        m["source_clip_id"] = None
    else:
        sid = m.get("source_clip_id")
        if not isinstance(sid, str) or not sid:
            _fail("matte.source_clip_id is required when mode != none")
    out["matte"] = m
    return out


def matte_reference(state: dict) -> str | None:
    """The committed matte source clip id, or None when the state
    carries no active matte."""
    m = (state or {}).get("matte") or {}
    if m.get("mode") in (None, "none"):
        return None
    return m.get("source_clip_id")


def check_matte_reference(clip_id: str, source_clip_id: str,
                          self_project_clips: set[str]) -> None:
    """Structural checks that do not need the whole timeline graph:
    self-reference + the source actually existing on the timeline.
    Cycle detection is ``check_matte_graph``."""
    if source_clip_id == clip_id:
        _fail(f"clip '{clip_id}' cannot matte-reference itself")
    if source_clip_id not in self_project_clips:
        _fail(f"matte source '{source_clip_id}' is not a clip on this "
              "timeline — cross-timeline/cross-project references are "
              "refused")


def check_matte_graph(edges: dict[str, str]) -> None:
    """Refuse cycles in the matte dependency graph. ``edges`` maps
    matted clip_id -> matte-source clip_id (active references only).
    Matte sources may themselves carry mattes — the graph must stay a
    DAG because evaluation is single-pass."""
    for start in edges:
        seen = {start}
        cur = start
        while cur in edges:
            cur = edges[cur]
            if cur in seen:
                _fail(f"matte dependency cycle through clip '{cur}' — "
                      "matte relationships must form a DAG")
            seen.add(cur)


def layer_needs_core(state: dict | None) -> bool:
    """True when the layer renders through the blend/matte stage
    instead of the legacy overlay node."""
    if not state or not state.get("enabled", True):
        return False
    if state.get("blend_mode", "normal") != "normal":
        return True
    return matte_reference(state) is not None


def admission_check(clips: list[dict], all_clip_ids: set[str]) -> None:
    """Export/preview admission: every ENABLED layer's matte reference
    must resolve and the graph must be acyclic — a committed invalid
    matte is a typed refusal, never silently ignored."""
    edges: dict[str, str] = {}
    for c in clips:
        st = (c.get("composite") or {}).get("layer")
        if not st or not st.get("enabled", True):
            continue
        sid = matte_reference(st)
        if sid is None:
            continue
        check_matte_reference(c["clip_id"], sid, all_clip_ids)
        edges[c["clip_id"]] = sid
    check_matte_graph(edges)
