"""C5-B — timeline export planning (pure logic, no process I/O).

Path decision, export profiles, and FFmpeg argv construction live
here so the adapter in adapters/timeline_export.py stays a thin
supervised-execution wrapper.

Path rules (deliberately strict):

- STREAM COPY only when every clip is byte-compatible: same codec,
  width, height, fps (rational), pix_fmt, stream timebase, no VFR,
  and identical audio layout — AND no clip is trimmed. Trimmed cuts
  land on packet boundaries under concat-copy, not frame edges, so
  any trim forces the encode path. Copy never "normalizes" anything.
- RE-ENCODE for everything else: per-segment trim → scale → pad →
  setsar → fps-normalize, then filter-concat at the timeline
  timebase. Audio: all-silent timelines stay silent; partial audio
  gets lavfi silence fill so concat a=1 is well-formed.

Frame-accurate trims only exist on the encode path.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from math import ceil as _ceil
from typing import Any

from app.domain import anim_render, motion_render

#: Validated initial profile set.
PROFILES: dict[str, dict[str, Any]] = {
    "source": {"width": None, "height": None,
               "note": "native dims/fps per source — copy if compatible"},
    "1080p": {"width": 1920, "height": 1080,
              "note": "fit inside 1920x1080, pad to exact even dims"},
    "720p": {"width": 1280, "height": 720,
             "note": "fit inside 1280x720, pad to exact even dims"},
}
CRF_MIN, CRF_MAX, CRF_DEFAULT = 14, 32, 23
#: Rough output-size estimates for disk preflight (bits/sec × dur).
_PROFILE_BITRATE = {"source": 8_000_000, "1080p": 8_000_000,
                    "720p": 5_000_000}


@dataclass(frozen=True)
class ClipSpec:
    """Normalized copy-compat descriptor for one clip's pinned source."""
    codec: str
    width: int
    height: int
    fps_num: int
    fps_den: int
    pix_fmt: str
    time_base: str
    vfr: bool
    audio: tuple  # ((codec, rate, channels, layout, tbase), ...)


def clip_spec(probe: dict[str, Any]) -> ClipSpec:
    audio = tuple(
        (a.get("codec", ""), a.get("sample_rate", 0), a.get("channels", 0),
         a.get("channel_layout", ""), a.get("time_base", ""))
        for a in (probe.get("audio") or []))
    num, den = _fps_rational(probe.get("fps") or 0)
    return ClipSpec(
        codec=probe.get("codec") or "", width=probe.get("width") or 0,
        height=probe.get("height") or 0, fps_num=num, fps_den=den,
        pix_fmt=probe.get("pix_fmt") or "",
        time_base=probe.get("time_base") or "",
        vfr=bool(probe.get("vfr")), audio=audio)


def _fps_rational(fps: float) -> tuple[int, int]:
    f = Fraction(float(fps)).limit_denominator(1001)
    return (f.numerator or 1, f.denominator or 1)


def untrimmed(clip: dict) -> bool:
    return (clip["in_frame"] == 0
            and clip["out_frame"] == (clip.get("source") or {})
            .get("frames"))


def choose_path(edl: dict, probes: list[dict]) -> tuple[str, str]:
    """(path, reason) — 'copy' only under the strict rules above."""
    clips = edl.get("clips") or []
    if not clips:
        return "encode", "empty timeline"
    if len(clips) != len(probes):
        return "encode", "missing probe data"
    specs = [clip_spec(p) for c, p in zip(clips, probes)]
    if any(not s.codec for s in specs):
        return "encode", "a source has no decodable video stream"
    first = specs[0]
    if any(s != first for s in specs):
        return "encode", "sources differ in codec/dims/fps/pixfmt/timebase/audio"
    if first.vfr:
        return "encode", "variable-frame-rate source needs normalization"
    if not all(untrimmed(c) for c in clips):
        return "copy-not-exact", \
            "trims requested — re-encoding for frame-exact cuts"
    return "copy", "all sources share one stream spec and are untrimmed"


def resolve_profile(edl: dict, profile: str) -> dict[str, Any]:
    """Concrete target geometry: {width, height, fps_num, fps_den}.
    'source' adopts the first clip's own dims + fps."""
    if profile not in PROFILES:
        raise ValueError(f"unknown export profile '{profile}'")
    tb = edl.get("timebase") or {"num": 24, "den": 1}
    spec = PROFILES[profile]
    first = (edl.get("clips") or [{}])[0].get("source") or {}
    if profile == "source":
        w = first.get("width") or 0
        h = first.get("height") or 0
        num = first.get("fps_num") or tb["num"]
        den = first.get("fps_den") or tb["den"]
    else:
        w, h = spec["width"], spec["height"]
        num, den = tb["num"], tb["den"]
    # h264 needs even dims — odd values round DOWN, never stretch.
    w -= w % 2
    h -= h % 2
    if w < 2 or h < 2:
        raise ValueError("export geometry is too small")
    return {"width": w, "height": h, "fps_num": int(num),
            "fps_den": int(den), "profile": profile}


def est_output_bytes(edl: dict, profile: str) -> int:
    """Conservative size estimate for disk preflight: bitrate × total
    duration + 20% container overhead + 64 MiB floor."""
    dur = float(edl.get("total_duration_s") or 0)
    rate = _PROFILE_BITRATE.get(profile, _PROFILE_BITRATE["source"])
    return int(dur * rate / 8 * 1.2) + 64 * 1024 * 1024


def _flt(v: float | int) -> str:
    return f"{v:.6f}".rstrip("0").rstrip(".") or "0"


_ENCODER_CACHE: dict[str, str] = {}

#: Software H.264 encoders in preference order — libx264 on full dev
#: builds, libopenh264 in the bundled LGPL ffmpeg. Hardware encoders
#: (nvenc/amf/mf) are deliberately NOT picked: output must be
#: deterministic across machines.
_H264_CANDIDATES = ("libx264", "libopenh264")


def h264_encoder(ffmpeg: str, runner) -> str:
    """First available software H.264 encoder for THIS binary.
    `ffmpeg -h encoder=X` exits 0 only when X is compiled in — bounded
    output, unlike `-encoders` whose listing overflows the capture
    tail."""
    if ffmpeg in _ENCODER_CACHE:
        return _ENCODER_CACHE[ffmpeg]
    for cand in _H264_CANDIDATES:
        r = runner([ffmpeg, "-hide_banner", "-h", f"encoder={cand}"],
                   timeout_s=15.0)
        # `-h encoder=X` exits 0 even when X isn't compiled — the
        # failure text is short and lands in the tail; a real
        # encoder's help is long (its "Encoder X" header is truncated
        # away) but never contains the rejection string.
        out = r.get("output_tail") or ""
        if "is not recognized" not in out:
            _ENCODER_CACHE[ffmpeg] = cand
            return cand
    raise ValueError(
        "no software H.264 encoder in the resolved ffmpeg "
        f"({ffmpeg}) — need libx264 or libopenh264")


# ---------------- N1-D — multitrack composite ----------------
#
# Compositing rules (deterministic, documented):
# - Only `visible` lanes contribute pixels; only lanes that are BOTH
#   visible and unmuted contribute audio. Lanes holding no clips are
#   inert (nothing is silently dropped — they simply have no frames).
# - Lane stacking follows the documented track model: `position` is
#   the stack order — 0 is the BOTTOM layer, higher positions
#   composite on top. Chain order is position ascending (bottom
#   first). The editor draws position 0 highest on screen — it is
#   the base layer, not the top picture.
# - Each clip is scaled to FIT inside the canvas (aspect preserved)
#   and centered; surrounding canvas pixels from lower lanes show
#   through — there is no per-clip transform model yet, so nothing
#   invents geometry.
# - Timeline gaps and uncovered canvas render black (color= base).
# - Audio: each audio-bearing clip's source audio is trimmed to its
#   source range and positioned at its timeline start by prepending
#   integer-sample silence (atrim=end_sample + concat — sample-exact,
#   no millisecond quantization), then summed with a full-length
#   silent base via amix normalize=0 + limiter, so gaps are silent,
#   overlaps are mixed once (never duplicated), and loud overlaps
#   limit rather than clip.
# - Output duration is exact: program_end_frames / timeline_fps as a
#   rational second count; the fps filter quantizes every input.
#
# N2-E — dedicated audio lanes render through the same graph:
# - Audibility (N2-C contract): visible + unmuted + in the solo set
#   when any lane is soloed; hidden/muted/non-solo lanes contribute
#   no audio (video lanes still show picture — solo is audio-only).
# - The effective-gain contract (docs/n2d-fades.md) is applied as one
#   multiplicative envelope per clip: clip gain + track gain folded
#   into a single dB sum, automation interpolated in dB at native
#   sample rate, fades and crossfade envelopes as afade anchors in
#   source units — nothing is applied twice.
# - Satisfied crossfades extend the pair's streams into their source
#   handles (out-clip tail → win_end, in-clip head → win_start) and
#   apply complementary fade envelopes over the window. A record
#   reporting satisfied=false on an AUDIBLE lane fails closed.
# - Quantization happens at exactly one documented point per value:
#   timeline frames → 48 kHz samples (or native-rate source units for
#   envelope anchors) via round-half-up on exact rationals.

AUDIO_RATE = 48000  # output sample rate (contract: initially 48 kHz)

#: afade curve names for the pinned fade-curve vocabulary: tri =
#: linear slope; qsin = quarter-sine — the sin/cos pair whose in+out
#: envelopes sum to unity power (the equal-power contract); hsin =
#: the sin² S-curve (gentle at both ends); exp = a fixed exponential
#: ramp. N2-F adds s_curve → hsin and exponential → exp.
_FADE_CURVE = {"linear": "tri", "equal_power": "qsin",
               "s_curve": "hsin", "exponential": "exp"}


def _q(v: Fraction) -> int:
    """Round-half-up of an exact rational — the single documented
    quantization rule for frame→sample conversions."""
    return int(v + Fraction(1, 2))


def _audible(track: dict, solo_set: set[str]) -> bool:
    """N2-C precedence: hidden → silent; muted → silent; a non-empty
    solo set silences everything outside it."""
    if not track.get("visible", True):
        return False
    if track.get("muted"):
        return False
    return not solo_set or track["id"] in solo_set


def _video_entry(c: dict, t: dict, start: Fraction, extent: Fraction,
                 tl_fps: Fraction, src_fps: Fraction,
                 probes: dict[str, dict]) -> dict:
    """One video-lane plan entry — the clip's composite instruction:
    timeline window, source trim window, committed anim/spatial/mask/
    composite state and pinned source geometry. Used for composited
    clips and for matte-source-only clips alike."""
    src = c.get("source") or {}
    in_f, out_f = int(c["in_frame"]), int(c["out_frame"])
    in_s = Fraction(in_f) / src_fps
    dur_s = Fraction(out_f - in_f) / src_fps
    occ_end = _ceil(start + extent)  # lane occupancy rule (ceil)
    probe = probes.get(c["clip_id"]) or {}
    has_audio = bool(probe.get("audio"))
    return {
        "clip_id": c["clip_id"], "sha256": c["sha256"],
        "track_position": int(t["position"]),
        "muted": bool(t.get("muted")),
        "start_frame": int(start),
        "occ_end_frame": occ_end,
        "tl_start_s": start / tl_fps,
        "tl_end_s": (start + extent) / tl_fps,
        "in_s": in_s, "dur_s": dur_s,
        "has_audio": has_audio,
        # I6 — committed animation state + the geometry the render
        # expressions evaluate against. `anim_cf0` is the clip-local
        # frame at stream position 0 (0 here; staged subplans
        # rebase it when a clip's stream starts mid-clip).
        "animation": c.get("animation"),
        # AVEP-3-I1 — committed spatial binding state. An ENABLED
        # binding renders through the canonical delta composition
        # (I5): pinned geometry + evaluated-frame leaves under the
        # shared evaluation bound; disabled/absent stays inert.
        "spatial": c.get("spatial"),
        # AVEP-4-I2 — resolved maskstack/v1 (null without masks);
        # enabled masks render through the canonical alpha
        # pipeline via a generated mask stream + alphamerge.
        "masks": c.get("masks"),
        # AVEP-4-I5 — resolved composite/v1 layer state (null layer
        # when the clip carries none → inert neutral path).
        "composite": c.get("composite"),
        "in_frame": in_f,
        "src_fps_num": src_fps.numerator,
        "src_fps_den": src_fps.denominator,
        "src_w": int(src.get("width") or 0),
        "src_h": int(src.get("height") or 0),
        "anim_cf0": 0,
    }


def composite_plan(edl: dict, probes: dict[str, dict]) -> dict:
    """Resolve an `ade-edl/2` document into render instructions.

    Returns {"clips": [video-composite entries],
             "audio_clips": [mixed-audio entries],
             "program_frames": Fraction, "fps_num": int, "fps_den": int}.
    `probes` maps clip_id -> probe metadata (has_audio, sample rates)."""
    tb = edl.get("timebase") or {"num": 24, "den": 1}
    tl_fps = Fraction(int(tb["num"]), int(tb["den"]))
    tracks = {t["id"]: t for t in edl.get("tracks") or []}
    solo_set = {t["id"] for t in tracks.values()
                if t.get("solo") and t.get("kind") != "overlay"}
    out_clips: list[dict[str, Any]] = []
    audio_clips: dict[str, dict[str, Any]] = {}
    hidden_clips: dict[str, tuple[dict, dict]] = {}
    end_frames = Fraction(0)
    for c in edl.get("clips") or []:
        t = tracks.get(c.get("track_id"))
        if t is None or not t.get("visible", True):
            # AVEP-4-I5 — hidden-lane video clips are still admissible
            # matte sources: their evaluated streams emit but never
            # composite (and never contribute audio — the hidden-lane
            # contract is unchanged).
            if t is not None and t.get("kind") != "audio":
                hidden_clips[c["clip_id"]] = (c, t)
            continue  # hidden lanes contribute nothing at all
        src = c.get("source") or {}
        src_fps = Fraction(int(src.get("fps_num") or tb["num"]),
                           int(src.get("fps_den") or tb["den"]))
        in_f, out_f = int(c["in_frame"]), int(c["out_frame"])
        extent = Fraction(c["timeline_frames"]["num"],
                          c["timeline_frames"]["den"])
        start = Fraction(int(c["start_frames"]))
        end_frames = max(end_frames, start + extent)
        audible = _audible(t, solo_set)
        if t.get("kind") == "audio":
            probe = probes.get(c["clip_id"]) or {}
            astreams = probe.get("audio") or []
            # Fresh probe wins; validate-time falls back to the rate
            # pinned in the document at EDL generation.
            rate = int(probe.get("sample_rate") or 0) \
                or (int(astreams[0].get("sample_rate") or 0)
                    if astreams else 0) \
                or int(src.get("sample_rate") or 0)
            if audible:
                if rate <= 0:
                    raise ValueError(
                        f"audio clip {c['clip_id']} has no measured "
                        "sample rate — cannot place it sample-exactly")
                audio_clips[c["clip_id"]] = _audio_entry(
                    c, t, start, extent, rate)
            continue
        # video lane — picture composites; embedded audio joins the mix
        entry = _video_entry(c, t, start, extent, tl_fps, src_fps,
                             probes)
        anim_render.check_clip_renderable(entry, tl_fps,
                                          paths=edl.get("paths"))
        out_clips.append(entry)
        has_audio = entry["has_audio"]
        if has_audio and audible:
            audio_clips[c["clip_id"]] = {
                "clip_id": c["clip_id"], "sha256": c["sha256"],
                "embedded": True,
                "in_s": entry["in_s"], "dur_s": entry["dur_s"],
                "tl_start_s": start / tl_fps,
                "start_tl": start,
                "track_db": float(t.get("gain_db") or 0.0),
                "clip_db": 0.0, "automation": [], "xf": None,
                "fade_in": None, "fade_out": None,
                # N3-A — lane automation DOES apply to embedded audio
                # (it's a lane-level envelope of timeline position,
                # not a clip edit); clip fades/automation/xf still
                # don't exist here.
                "track_auto": _track_pts(t),
                "track_auto_interp": str(t.get("automation_interp")
                                         or "linear"),
            }
    # AVEP-4-I5 — matte-source resolution + admission: every ENABLED
    # composite layer's matte reference must resolve to a clip on this
    # timeline and the dependency graph must be acyclic — a committed
    # invalid matte is a typed refusal, never silently ignored.
    from app.domain import composite as _comp
    all_ids = {c["clip_id"] for c in edl.get("clips") or []}
    _comp.admission_check(out_clips, all_ids)
    visible_ids = {e["clip_id"] for e in out_clips}
    matte_clips: list[dict[str, Any]] = []
    for e in out_clips:
        layer = (e.get("composite") or {}).get("layer")
        if not layer or not layer.get("enabled", True):
            continue
        sid = _comp.matte_reference(layer)
        if sid is None or sid in visible_ids:
            continue
        hc = hidden_clips.get(sid)
        if hc is None:
            continue  # audio-lane or dangling — admission_check
            # already refused dangling refs; audio kinds never
            # reach here (bind-time refusal + lane check below).
        hc_doc, hc_track = hc
        src = hc_doc.get("source") or {}
        src_fps = Fraction(int(src.get("fps_num") or tb["num"]),
                           int(src.get("fps_den") or tb["den"]))
        mentry = _video_entry(
            hc_doc, hc_track,
            Fraction(int(hc_doc["start_frames"])),
            Fraction(hc_doc["timeline_frames"]["num"],
                     hc_doc["timeline_frames"]["den"]),
            tl_fps, src_fps, probes)
        mentry["matte_only"] = True
        anim_render.check_clip_renderable(mentry, tl_fps,
                                          paths=edl.get("paths"))
        matte_clips.append(mentry)
        visible_ids.add(sid)
    # Crossfades — only satisfied records on audible lanes extend the
    # pair's streams; an unsatisfied record there fails closed.
    for x in edl.get("crossfades") or []:
        out_c = audio_clips.get(x.get("out_clip_id"))
        in_c = audio_clips.get(x.get("in_clip_id"))
        if out_c is None and in_c is None:
            continue  # pair's lane is inaudible — nothing renders
        if out_c is None or in_c is None or not x.get("satisfied"):
            raise ValueError(
                "crossfade on an audible lane is no longer satisfied "
                "— undo the move or clear the record before export")
        if out_c["embedded"] or in_c["embedded"]:
            raise ValueError(
                "crossfade references a video-lane clip — the "
                "document is inconsistent")
        _apply_xf(x, out_c, in_c, tl_fps)
    # Bottom lane (lowest position) first; same-lane ties by start.
    out_clips.sort(key=lambda c: (c["track_position"],
                                  c["tl_start_s"], c["clip_id"]))
    # AVEP-3-I5 — the document-level render context: the FULL clip
    # inventory (not the windowed composite subset), track map,
    # pinned path geometry and the timeline-scope camera state. The
    # camera/follow evaluation and the follow target resolver run
    # over this view so a stage window's temporal reconstruction
    # reaches across the boundary — no segment-local reset.
    camera_ctx = {
        "clips": edl.get("clips") or [],
        "tracks": tracks,
        "paths": edl.get("paths") or {},
        "camera_timeline": edl.get("camera_timeline") or {},
        # AVEP-4-I3 — the binding's timeline scope + pinned track docs
        # for enabled tracking-camera bindings.
        "timeline_id": edl.get("timeline_id"),
        "trackcamera_tracks": edl.get("trackcamera_tracks") or {},
    }
    return {"clips": out_clips,
            "audio_clips": list(audio_clips.values()),
            "program_frames": end_frames,
            "fps_num": tl_fps.numerator, "fps_den": tl_fps.denominator,
            # I5 — pinned geometry + document render context; the
            # absolute timeline-frame origin this plan renders (the
            # staged subplan rebases it to its window start).
            "paths": camera_ctx["paths"],
            "camera_ctx": camera_ctx,
            # AVEP-4-I2 — pinned atomic-track/v1 docs for enabled
            # mask bindings (immutable render authority, same class
            # as pinned paths).
            "mask_tracks": edl.get("mask_tracks") or {},
            # AVEP-4-I5 — evaluated-stream-only matte sources (hidden-
            # lane clips referenced by enabled mattes): emitted for
            # matte sampling, never composited, never audible.
            "matte_clips": matte_clips,
            "tl_frame_origin": 0}


def _track_pts(t: dict) -> list[dict[str, Any]]:
    """N3-A — lane automation keyframes [{at_tl (Fraction timeline
    frames, ABSOLUTE), gain_db}]."""
    return [{"at_tl": Fraction(int(p["at_tl_frames"])),
             "gain_db": float(p["gain_db"])}
            for p in (t.get("automation") or [])]


def _audio_entry(c: dict, t: dict, start: Fraction, extent: Fraction,
                 rate: int) -> dict:
    """One dedicated-lane audio input: source segment + timeline
    placement + envelope params, all in exact units. `start`/`extent`
    are the clip's occupancy in timeline frames (Fractions)."""
    in_f, out_f = int(c["in_frame"]), int(c["out_frame"])
    fades = c.get("fades") or {}
    fin, fout = fades.get("in") or {}, fades.get("out") or {}
    auto = [{
        # keyframe offsets are clip-local occupancy tl-frames — the
        # stream-local source offset is resolved at argv build time
        # (after any xf head extension shifts the stream start).
        "off_tl": Fraction(int(p["at_frames"])),
        "gain_db": float(p["gain_db"])}
        for p in (c.get("automation") or [])]
    return {
        "clip_id": c["clip_id"], "sha256": c["sha256"],
        "embedded": False,
        "rate": rate,
        "seg_start_src": in_f, "seg_end_src": out_f,
        "extent_src": out_f - in_f,  # occupancy in source units
        "start_tl": start, "extent_tl": extent,  # occupancy (Fractions)
        "head_tl": Fraction(0), "head_src": 0,
        "tail_src": 0,  # xf handle extension mutates these
        "clip_db": float(c.get("gain_db") or 0.0),
        "track_db": float(t.get("gain_db") or 0.0),
        "fade_in": {"n": int(fin.get("units") or 0),
                    "curve": fin.get("curve") or "linear"},
        "fade_out": {"n": int(fout.get("units") or 0),
                     "curve": fout.get("curve") or "linear"},
        "automation": auto,
        "automation_interp": str(c.get("automation_interp")
                                 or "linear"),
        # N3-A — lane automation folded into the same dB sum, keyed
        # at absolute timeline frames.
        "track_auto": _track_pts(t),
        "track_auto_interp": str(t.get("automation_interp")
                                 or "linear"),
        "xf": None,
    }


def _apply_xf(x: dict, out_c: dict, in_c: dict, tl_fps: Fraction) -> None:
    """Extend a satisfied pair's streams into their source handles and
    anchor the complementary window envelopes (docs/n2d-fades.md)."""
    S, E = Fraction(int(x["tl_start"])), Fraction(
        int(x["tl_start"]) + int(x["tl_frames"]))
    curve = _FADE_CURVE.get(x.get("curve")) or "tri"
    # Source-unit conversion: tl frames → this clip's native samples.
    def src(tl_f: Fraction, rate: int) -> int:
        return _q(tl_f * rate / tl_fps)
    # out-clip: render end extends to E via tail handle; fade-out over
    # the window — anchored in stream-local source units.
    out_tail_tl = E - (out_c["start_tl"] + out_c["extent_tl"])
    out_c["tail_src"] = src(out_tail_tl, out_c["rate"])
    out_c["seg_end_src"] += out_c["tail_src"]
    out_c["xf"] = {
        "role": "out", "curve": curve,
        "off": src(S - out_c["start_tl"], out_c["rate"]),
        "n": src(E - S, out_c["rate"])}
    # in-clip: render start pulls back to S via head handle; fade-in
    # starts at stream offset 0 (the extended stream begins at S).
    in_head_tl = in_c["start_tl"] - S
    in_c["head_tl"] = in_head_tl
    in_c["head_src"] = src(in_head_tl, in_c["rate"])
    in_c["seg_start_src"] -= in_c["head_src"]
    in_c["xf"] = {
        "role": "in", "curve": curve,
        "off": 0, "n": src(E - S, in_c["rate"])}


def composite_canvas(plan: dict, profile: str,
                     probes: dict[str, dict]) -> dict[str, Any]:
    """Canvas geometry for a composite. Fixed profiles keep their
    dims; 'source' = max source dims across contributing clips
    (even-rounded), timeline timebase for fps either way."""
    if profile not in PROFILES:
        raise ValueError(f"unknown export profile '{profile}'")
    num, den = plan["fps_num"], plan["fps_den"]
    if profile == "source":
        w = h = 0
        for c in plan["clips"]:
            meta = probes.get(c["clip_id"]) or {}
            w = max(w, int(meta.get("width") or 0))
            h = max(h, int(meta.get("height") or 0))
    else:
        w, h = PROFILES[profile]["width"], PROFILES[profile]["height"]
    if not plan["clips"] and plan.get("audio_clips"):
        w = w or 1280  # audio-only render: fixed black canvas
        h = h or 720
    w -= w % 2
    h -= h % 2
    if w < 2 or h < 2:
        raise ValueError("export geometry is too small")
    return {"width": w, "height": h, "fps_num": num, "fps_den": den,
            "profile": profile}


def _blend_core(cur: str, lay: str, i: int, ffmode: str,
                out: str) -> list[str]:
    """AVEP-4-I5 — the separable-blend source-over core.

    For source layer ``lay`` (full-canvas RGBA, straight alpha) over
    accumulated backdrop ``cur``, emits the W3C/PDF separable-blend
    compositing decomposition in qualified ffmpeg primitives only:

      Co = αb·Cb·(1−αs) + αs·Cs·(1−αb) + αs·αb·B(Cb, Cs)
      αo = αs + αb·(1−αs)   [= screen(αs, αb)]

    t3/t2/t1 are the three terms; ``blend`` supplies B, the alpha
    multiplies and the alpha union; ``alphamerge`` rejoins. Straight-
    alpha throughout — blend functions never see premultiplied color.
    Both inputs are full-canvas, timeline-anchored streams, so every
    pair is frame-synchronous; a fully-transparent layer (outside its
    window) yields identity passthrough by construction.
    """
    # NB every label must have exactly ONE consumer: ffmpeg's graph
    # parser silently rebinds a twice-used label and the shared frame
    # buffer is then clobbered by in-place filter writes. cbr/csr feed
    # two blends each, so both go through an explicit split tap.
    return [
        f"[{cur}]format=rgba,split=2[cbb{i}][cba{i}]",
        f"[cba{i}]alphaextract,format=rgb24,split=4"
        f"[ab1{i}][ab2{i}][ab3{i}][ab4{i}]",
        f"[cbb{i}]format=rgb24,split=2[cbrB{i}][cbrT{i}]",
        f"[{lay}]split=2[csb{i}][csa{i}]",
        f"[csa{i}]alphaextract,format=rgb24,split=4"
        f"[as1{i}][as2{i}][as3{i}][as4{i}]",
        f"[csb{i}]format=rgb24,split=2[csrB{i}][csrT{i}]",
        # ffmpeg blend input0 = TOP, input1 = BOTTOM — B(Cb,Cs) wants
        # the source layer on top for normal/darken/lighten/difference.
        # EXCEPTION 'overlay': ffmpeg overlays with the TOP as the
        # reference while W3C references the BACKDROP — Cb goes on top.
        f"[{('cbrB' if ffmode == 'overlay' else 'csrB')}{i}]"
        f"[{('csrB' if ffmode == 'overlay' else 'cbrB')}{i}]"
        f"blend=all_mode='{ffmode}'[B{i}]",
        f"[B{i}][as1{i}]blend=all_mode='multiply'[B1{i}]",
        f"[B1{i}][ab1{i}]blend=all_mode='multiply'[t1{i}]",
        f"[ab2{i}]negate[abn{i}]",
        f"[csrT{i}][as2{i}]blend=all_mode='multiply'[c2{i}]",
        f"[c2{i}][abn{i}]blend=all_mode='multiply'[t2{i}]",
        f"[as3{i}]negate[asn{i}]",
        f"[cbrT{i}][ab3{i}]blend=all_mode='multiply'[c3{i}]",
        f"[c3{i}][asn{i}]blend=all_mode='multiply'[t3{i}]",
        f"[t1{i}][t2{i}]blend=all_mode='addition'[s12{i}]",
        f"[s12{i}][t3{i}]blend=all_mode='addition'[rgb{i}]",
        f"[as4{i}][ab4{i}]blend=all_mode='screen'[ao{i}]",
        f"[rgb{i}]format=rgba[rgba{i}]",
        f"[rgba{i}][ao{i}]alphamerge[{out}]",
    ]


def build_composite_argv(ffmpeg: str, plan: dict, paths: dict[str, str],
                         canvas: dict, crf: int, out_path: str,
                         encoder: str = "libx264",
                         script_path: str | None = None,
                         limiter: bool = True,
                         audio_codec: str = "aac",
                         mask_paths: dict[str, str] | None = None):
    """One-pass multitrack render. `paths` maps clip_id -> resolved
    source file (pinned-sha CAS path). Graph:

      color=black:WxH:fps:d=DUR [base]
      per clip: [i:v] trim→setpts→fps→scale(fit) [c{i}]
      chain:    [base][c0]overlay=center+eof_action=pass [o0]
                [o_{k-1}][c{k}]overlay=... [v]
      audio:    anullsrc base + per-clip atrim→adelay → amix
                (duration=first, normalize=0) → alimiter [a]

    N3-D argv bound: with ``script_path`` the graph is returned for the
    caller to write to the job work dir and ``-/filter_complex`` —
    FFmpeg ≥7 reads an option's argument from a file (the
    ``-filter_complex_script`` option itself was removed in 8.0) —
    is used instead of an inline graph (Windows' ~32k command-line
    limit fails ~240-clip timelines otherwise). Inputs are deduplicated
    by resolved path — N clips on one asset produce ONE ``-i`` plus
    ``split``/``asplit`` fan-out in the graph — so input count is
    bounded by unique sources, not clip count. Returns the argv list,
    or ``(argv, script_text)`` when ``script_path`` is set.
    """
    W, H = canvas["width"], canvas["height"]
    fps = f"{canvas['fps_num']}/{canvas['fps_den']}"
    tl_fps = Fraction(canvas["fps_num"], canvas["fps_den"])
    dur = plan["program_frames"] / tl_fps
    dur_s = _flt(float(dur))
    clips = plan["clips"]
    # AVEP-4-I5 — matte-source-only clips emit evaluated streams but
    # never composite; they consume inputs/splits like any other.
    mclips = plan.get("matte_clips") or []
    allv = clips + mclips
    a_inputs = plan.get("audio_clips") or []
    # dedupe -i by resolved path; count stream consumers per input
    need: dict[str, dict[str, int]] = {}
    for c in allv:
        need.setdefault(paths[c["clip_id"]], {"v": 0, "a": 0})["v"] += 1
    for a in a_inputs:
        need.setdefault(paths[a["clip_id"]], {"v": 0, "a": 0})["a"] += 1
    inputs = list(need)
    uidx = {p: i for i, p in enumerate(inputs)}
    argv = [ffmpeg, "-y", "-hide_banner", "-v", "error"]
    for p in inputs:
        argv += ["-i", p]
    # AVEP-4-I2 — generated mask alpha streams: one lossless ffv1
    # input per mask-enabled clip (the adapter writes them into the
    # job work dir). Index-ordered after every source input.
    mask_paths = mask_paths or {}
    masked = [c for c in allv
              if mask_paths.get(c["clip_id"])
              and any(m.get("enabled", True)
                      for m in ((c.get("masks") or {})
                                .get("masks") or []))]
    midx = {c["clip_id"]: len(inputs) + k
            for k, c in enumerate(masked)}
    for c in masked:
        argv += ["-i", mask_paths[c["clip_id"]]]
    vc: dict[str, int] = {p: 0 for p in inputs}
    ac: dict[str, int] = {p: 0 for p in inputs}
    parts: list[str] = []
    for p in inputs:
        i, u = uidx[p], need[p]
        if u["v"] > 1:
            parts.append(f"[{i}:v]split={u['v']}" + "".join(
                f"[sv{i}_{k}]" for k in range(u["v"])))
        if u["a"] > 1:
            parts.append(f"[{i}:a]asplit={u['a']}" + "".join(
                f"[sa{i}_{k}]" for k in range(u["a"])))

    def vspec(p: str) -> str:
        if need[p]["v"] == 1:
            return f"{uidx[p]}:v"
        k = vc[p]; vc[p] += 1
        return f"sv{uidx[p]}_{k}"

    def aspec(p: str) -> str:
        if need[p]["a"] == 1:
            return f"{uidx[p]}:a"
        k = ac[p]; ac[p] += 1
        return f"sa{uidx[p]}_{k}"

    # ── AVEP-4-I5 layer analysis (before emission) ────────────────
    # matte_src: matted clip_id -> matte-source clip_id (ENABLED
    # layers only — disabled state is inert). norm_needed: clips whose
    # evaluated stream must normalize to full-canvas RGBA — core-mode
    # layers (blend/matte active) and every matte source.
    from app.domain import composite as _comp
    layer_of = {c["clip_id"]: (c.get("composite") or {}).get("layer")
                for c in allv}
    matte_src: dict[str, str] = {}
    for c in clips:
        st = layer_of[c["clip_id"]]
        if st and st.get("enabled", True):
            sid = _comp.matte_reference(st)
            if sid:
                matte_src[c["clip_id"]] = sid
    norm_needed = set(matte_src.values()) | {
        c["clip_id"] for c in clips
        if _comp.layer_needs_core(layer_of[c["clip_id"]])}

    parts.append(
        f"color=c=black:s={W}x{H}:r={fps}:d={dur_s},format=yuv420p[base]")
    # ── Phase A: evaluated layer streams ──────────────────────────
    # Every clip's canonical evaluated stream [cv{i}] emits first —
    # labels exist before ANY composition consumption regardless of
    # stack order (matte references can point up or down the stack).
    #
    # Link discipline: ffmpeg's graph parser does not error on a label
    # consumed by two filters — the second consumer silently reads a
    # clobbered shared buffer (blend/negate write in place when the
    # frame appears unreferenced). Every fan-out therefore goes
    # through an explicit split whose taps are queued in eval_taps /
    # norm_taps and popped in deterministic consumption order:
    #   eval taps: [0] = canvas normalization (if needed), [1] = the
    #              plain-overlay composition in phase B.
    #   norm taps: [0] = the clip's own blend/matte composition,
    #              [1..] = each matted layer that samples it as a
    #              matte source (popped at the referencing layer's
    #              composition turn, in stack order).
    clip_ids = {c["clip_id"] for c in clips}
    matte_use: dict[str, int] = {}
    for s in matte_src.values():
        matte_use[s] = matte_use.get(s, 0) + 1
    eval_taps: dict[str, list[str]] = {}
    norm_taps: dict[str, list[str]] = {}
    for i, c in enumerate(allv):
        in_s = float(c["in_s"])
        end_s = float(c["in_s"] + c["dur_s"])
        # I6 — committed animation renders through the geq inverse-
        # affine remap on a transparent canvas-padded frame; None keeps
        # the byte-identical legacy fit chain (IA-R04).
        achain = anim_render.clip_chain(c, canvas, tl_fps,
                                        paths=plan.get("paths"))
        tail = (achain if achain is not None else
                f"scale=w={W}:h={H}:force_original_aspect_ratio=decrease")
        if c["clip_id"] in midx:
            # AVEP-4-I2 — canonical mask alpha application: the
            # generated mask stream (clip-span frames at source fps,
            # frame i ↔ source frame in_frame+i) is windowed by the
            # same in_s offset, rate-matched, then multiplied into the
            # clip's alpha — α_out = α_src·α_mask, preserving source
            # transparency exactly and introducing no unintended
            # opaque pixels. Application happens clip-locally BEFORE
            # placement/animation/spatial transforms — the documented
            # composition order.
            src_fps = Fraction(int(c["src_fps_num"]),
                               int(c["src_fps_den"]))
            origin = Fraction(int(c["in_frame"])) / src_fps
            rel = in_s - origin          # mask-stream window start
            parts.append(
                f"[{vspec(paths[c['clip_id']])}]trim="
                f"start={_flt(in_s)}:end={_flt(end_s)},"
                f"setpts=PTS-STARTPTS+{_flt(c['tl_start_s'])}/TB,"
                f"fps={fps},format=rgba,split=2[cva{i}][cvb{i}]")
            parts.append(
                f"[{midx[c['clip_id']]}:v]trim="
                f"start={_flt(rel)}:end={_flt(rel + c['dur_s'])},"
                f"setpts=PTS-STARTPTS,fps={fps},"
                f"format=gray[cm{i}]")
            parts.append(f"[cva{i}]alphaextract[cae{i}]")
            parts.append(
                f"[cae{i}][cm{i}]blend=all_mode='multiply'"
                f"[cam{i}]")
            parts.append(
                f"[cvb{i}][cam{i}]alphamerge,{tail}[c{i}]")
        else:
            parts.append(
                f"[{vspec(paths[c['clip_id']])}]trim="
                f"start={_flt(in_s)}:end={_flt(end_s)},"
                # PTS carries the clip's TIMELINE position — overlay
                # draws the secondary while main pts is inside it;
                # resetting to 0 would consume every clip at output
                # frame 0 and drop everything not starting at the
                # origin (eof_action=pass).
                f"setpts=PTS-STARTPTS+{_flt(c['tl_start_s'])}/TB,"
                f"fps={fps},{tail}[c{i}]")
        cid = c["clip_id"]
        euse = (1 if cid in norm_needed else 0) + (
            1 if cid in clip_ids
            and not _comp.layer_needs_core(layer_of[cid]) else 0)
        if euse > 1:
            taps = [f"cv{i}_{k}" for k in range(euse)]
            parts.append(f"[c{i}]split={euse}" + "".join(
                f"[{t}]" for t in taps))
            eval_taps[cid] = taps
        else:
            eval_taps[cid] = [f"c{i}"]
        if cid in norm_needed and (
                matte_use.get(cid, 0) or
                (cid in clip_ids
                 and _comp.layer_needs_core(layer_of[cid]))):
            # Canvas normalization for the blend/matte stage: the
            # evaluated frame composites onto a transparent canvas at
            # its qualified placement — a full-program stream whose
            # alpha is 0 outside the clip's presentation window. This
            # is the matte-source sample AND the blend-core input.
            pos = "x=0:y=0" if achain is not None else \
                "x=(main_w-overlay_w)/2:y=(main_h-overlay_h)/2"
            parts.append(
                f"color=c=black@0.0:s={W}x{H}:r={fps}:d={dur_s},"
                f"format=rgba[tb{i}]")
            parts.append(
                f"[tb{i}][{eval_taps[cid].pop(0)}]overlay={pos}:"
                f"eof_action=pass:"
                f"enable='gte(n,{c['start_frame']})"
                f"*lt(n,{c['occ_end_frame']})'[cnn{i}]")
            nuse = (1 if cid in clip_ids
                    and _comp.layer_needs_core(layer_of[cid]) else 0) \
                + matte_use.get(cid, 0)
            if nuse > 1:
                taps = [f"cn{i}_{k}" for k in range(nuse)]
                parts.append(f"[cnn{i}]split={nuse}" + "".join(
                    f"[{t}]" for t in taps))
                norm_taps[cid] = taps
            elif nuse == 1:
                norm_taps[cid] = [f"cnn{i}"]
    # ── Phase B: ordered composition ──────────────────────────────
    cur = "base"
    for i, c in enumerate(clips):
        cid = c["clip_id"]
        st = layer_of[cid]
        nxt = "v" if i == len(clips) - 1 else f"o{i}"
        achain = anim_render.clip_chain(c, canvas, tl_fps,
                                        paths=plan.get("paths"))
        if not _comp.layer_needs_core(st):
            pos = "x=0:y=0" if achain is not None else \
                "x=(main_w-overlay_w)/2:y=(main_h-overlay_h)/2"
            # Frame-index window [S, E): n is the output frame number
            # at the timeline rate — exact, no float-second leak.
            parts.append(
                f"[{cur}][{eval_taps[cid].pop(0)}]overlay={pos}:"
                f"eof_action=pass:"
                f"enable='gte(n,{c['start_frame']})"
                f"*lt(n,{c['occ_end_frame']})'[{nxt}]")
            cur = nxt
            continue
        lay = norm_taps[cid].pop(0)
        sid = matte_src.get(cid)
        if sid:
            # Per-layer matte evaluation: the source's evaluated
            # canvas-space stream (pre its own matte application)
            # multiplies the layer's alpha — alpha uses the source's
            # alpha channel; luma uses its declared BT.601 gray;
            # *_inv negates. The matte is fully transparent outside
            # the source's window — the layer contributes nothing.
            # A source outside this stage window emits no stream —
            # the matte is uniformly transparent here (deterministic
            # "no matte signal" semantics).
            mm = st["matte"]["mode"]
            extract = ("alphaextract" if mm.startswith("alpha")
                       else "format=gray")
            inv = ",negate" if mm.endswith("_inv") else ""
            parts.append(f"[{lay}]format=rgba,split=2[cxa{i}][cxb{i}]")
            parts.append(f"[cxa{i}]alphaextract[al{i}]")
            if norm_taps.get(sid):
                parts.append(
                    f"[{norm_taps[sid].pop(0)}]{extract}{inv}[m{i}]")
            elif inv:
                parts.append(
                    f"color=c=white:s={W}x{H}:r={fps}:d={dur_s},"
                    f"format=gray[m{i}]")
            else:
                parts.append(
                    f"color=c=black:s={W}x{H}:r={fps}:d={dur_s},"
                    f"format=gray[m{i}]")
            parts.append(
                f"[al{i}][m{i}]blend=all_mode='multiply'[am{i}]")
            parts.append(f"[cxb{i}][am{i}]alphamerge[cm{i}]")
            lay = f"cm{i}"
        # Every core layer — matted or blended — composes through the
        # separable Porter-Duff core in straight-alpha rgb24: for
        # 'normal' the terms collapse to exact source-over (B=Cs), and
        # unlike `overlay` no yuv420p chroma subsampling is applied to
        # the secondary — the matte edge keeps full fidelity.
        mode = st.get("blend_mode", "normal")
        parts += _blend_core(cur, lay, i,
                             _comp.BLEND_TO_FFMPEG[mode], nxt)
        cur = nxt
    # AVEP-3-I5 — the virtual camera is the POST-composite stage: the
    # composed frame remaps through the per-frame inverse camera
    # affine (motion_render.camera_chain). None = identity on every
    # rendered frame → byte-identical legacy output.
    cam_eval = plan.get("camera_eval")
    if cam_eval is not None:
        cchain = motion_render.camera_chain(plan, cam_eval, canvas)
        if cchain is not None:
            parts.append(f"[{cur}]{cchain}[vcam]")
            cur = "vcam"
    # Audio — every audible stream (video-embedded + dedicated lanes)
    # becomes a full-timeline stream via sample-exact leading silence,
    # then amix duration=first against a full-length silent base.
    a_inputs = plan.get("audio_clips") or []
    for a in a_inputs:
        a["stream"] = aspec(paths[a["clip_id"]])
    if a_inputs:
        a_parts = [f"anullsrc=r={AUDIO_RATE}:cl=stereo,"
                   f"atrim=0:{dur_s}[abase]"]
        mix_in = "[abase]"
        for j, a in enumerate(a_inputs):
            if a["embedded"]:
                proc = _embedded_chain(a["stream"], a, tl_fps)
                lead = round(float(a["tl_start_s"]) * AUDIO_RATE)
            else:
                proc = _lane_chain(a["stream"], a, tl_fps)
                lead = _q((a["start_tl"] - a["head_tl"])
                          * AUDIO_RATE / tl_fps)
            # C3 staged: a clip whose stream starts before the window
            # reports a negative lead — the post-envelope atrim inside
            # the chain already cuts it, so it plays from stage
            # position 0.
            if lead > 0:
                a_parts.append(
                    f"anullsrc=r={AUDIO_RATE}:cl=stereo,"
                    f"atrim=end_sample={lead}[sil{j}]")
                a_parts.append(f"{proc}[as{j}]")
                a_parts.append(
                    f"[sil{j}][as{j}]concat=n=2:v=0:a=1[am{j}]")
            else:
                a_parts.append(f"{proc}[am{j}]")
            mix_in += f"[am{j}]"
        mix_chain = (
            f"{mix_in}amix=inputs={len(a_inputs) + 1}:"
            f"duration=first:normalize=0"
            # Explicit limiter contract — never rely on defaults:
            # ceiling −0.45 dBFS, 5 ms attack / 50 ms release,
            # level=0 disables auto-makeup (default would boost
            # quiet mixes), latency=1 compensates the lookahead
            # delay so the mix stays sample-aligned. Staged
            # intermediates omit it — one pass applies at the final
            # concat so its state machine sees the whole program.
            + (",alimiter=limit=0.95:attack=5:release=50:"
               "level=0:latency=1" if limiter else "")
            + "[a]")
        a_parts.append(mix_chain)
        parts += a_parts
    graph = ";".join(parts)
    if script_path is not None:
        argv += ["-/filter_complex", script_path]
    else:
        argv += ["-filter_complex", graph]
    argv += ["-map", f"[{cur}]"]
    if a_inputs:
        if audio_codec == "aac":
            argv += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k",
                     "-ar", str(AUDIO_RATE)]
        else:
            argv += ["-map", "[a]", "-c:a", audio_codec]
    argv += ["-c:v", encoder]
    if encoder != "ffv1":
        argv += ["-preset", "fast", "-crf", str(crf)]
    argv += ["-pix_fmt", "yuv420p"]
    if out_path.endswith(".mp4"):
        argv += ["-movflags", "+faststart"]
    argv += ["-t", dur_s, out_path]
    if script_path is not None:
        return argv, graph
    return argv


def _lin(db: float) -> float:
    return 10.0 ** (db / 20.0)


def _embedded_chain(spec: str, a: dict, tl_fps: Fraction) -> str:
    """Video-embedded audio: seconds-based trim (the clip's source
    units are video frames), resample, stereo, track gain —
    fades/clip-automation/crossfades are audio-lane-only by domain
    rule. N3-A: TRACK automation still applies — it's a lane-level
    envelope keyed on absolute timeline frames, not a clip edit; the
    aeval runs at 48 kHz (post-resample), so `n` counts 48 k samples
    from stream start = the clip's timeline start."""
    in_s = float(a["in_s"])
    end_s = float(a["in_s"] + a["dur_s"])
    chain = (f"[{spec}]atrim=start={_flt(in_s)}:end={_flt(end_s)},"
             f"aresample={AUDIO_RATE},aformat=channel_layouts=stereo")
    tpts = a.get("track_auto") or []
    if tpts:
        tstep = a.get("track_auto_interp") == "step"
        offs = [_q((p["at_tl"] - a["start_tl"]) * AUDIO_RATE / tl_fps)
                for p in tpts]
        expr = (f"{_flt(a['track_db'])}"
                f"+({_seg_expr(offs, [p['gain_db'] for p in tpts],
                                tstep)})")
        env = f"pow(10,({expr})/20)"
        chain += f",aeval=exprs='val(0)*({env})|val(1)*({env})'"
    elif a["track_db"]:
        chain += f",volume={_flt(_lin(a['track_db']))}"
    return chain + ",asetpts=PTS-STARTPTS"


def _lane_chain(spec: str, a: dict, tl_fps: Fraction) -> str:
    """Dedicated-lane audio — the full N2-C/N2-D gain contract in one
    deterministic order, all envelope anchors in stream-local source
    units at the clip's native rate (resample LAST):

      atrim source segment (incl. borrowed xf handles)
      → asetpts=PTS-STARTPTS — REQUIRED: afade anchors start_sample
        on the frame PTS, which atrim leaves in source units; without
        the reset a trimmed or head-borrowed stream starts at a
        nonzero pts and its fade-in/out windows are already "past"
      → aformat stereo (2-channel layout before aeval's val(c))
      → gain envelope: aeval clip+track dB + automation interpolated
        linearly in dB over stream-local sample offsets — or a plain
        volume when no automation exists
      → afade fade-in / fade-out (edge-anchored, source units)
      → afade crossfade envelope (window-local)
      → aresample 48000 → asetpts.

    Everything multiplies the program signal exactly once; the dB sum
    lives in a single pow(10,x/20) so nothing double-applies."""
    rate = a["rate"]
    chain = (f"[{spec}]atrim=start_sample={a['seg_start_src']}"
             f":end_sample={a['seg_end_src']},"
             "asetpts=PTS-STARTPTS,"
             "aformat=channel_layouts=stereo")
    db_sum = a["clip_db"] + a["track_db"]
    if a["automation"] or a.get("track_auto"):
        chain += f",aeval=exprs='{_auto_exprs(a, db_sum, tl_fps)}'"
    elif db_sum:
        chain += f",volume={_flt(_lin(db_sum))}"
    fin, fout, xf = a["fade_in"], a["fade_out"], a["xf"]
    if fin["n"] > 0:
        chain += (f",afade=t=in:start_sample={a['head_src']}"
                  f":nb_samples={fin['n']}"
                  f":curve={_FADE_CURVE.get(fin['curve'], 'tri')}")
    if fout["n"] > 0:
        off = a["head_src"] + a["extent_src"] - fout["n"]
        chain += (f",afade=t=out:start_sample={off}"
                  f":nb_samples={fout['n']}"
                  f":curve={_FADE_CURVE.get(fout['curve'], 'tri')}")
    if xf is not None:
        kind = "in" if xf["role"] == "in" else "out"
        chain += (f",afade=t={kind}:start_sample={xf['off']}"
                  f":nb_samples={xf['n']}:curve={xf['curve']}")
    if "stage_skip_src" in a:
        # Staged: the stream kept its full original segment + anchors
        # so envelopes continue across the boundary exactly; cut the
        # stage window out of the rendered stream here.
        chain += (f",atrim=start_sample={a['stage_skip_src']}"
                  f":end_sample={a['stage_end_src']},asetpts=PTS-STARTPTS")
    return chain + f",aresample={AUDIO_RATE},asetpts=PTS-STARTPTS"


def _seg_expr(offs: list[int], gains: list[float],
              step: bool) -> str:
    """aeval fragment evaluating automation dB at stream-local sample
    n — linear-in-dB ramps between neighbors ('linear') or holds
    ('step'), flat outside the end points. `offs` are pre-quantized
    sample positions; identical positions collapse to a
    deterministic hold (the left value wins)."""
    expr = _flt(gains[-1])
    for i in range(len(offs) - 1, 0, -1):
        lo, hi, g_lo, g_hi = offs[i - 1], offs[i], gains[i - 1], gains[i]
        if hi <= lo:  # same quantized sample — deterministic step
            seg, cond = _flt(g_lo), f"eq(n,{lo})"
        elif step:  # step mode — hold lo's value up to hi
            seg, cond = _flt(g_lo), f"between(n,{lo},{hi - 1})"
        else:
            seg = (f"{_flt(g_lo)}+({_flt(g_hi - g_lo)})"
                   f"*(n-{lo})/{hi - lo}")
            cond = f"between(n,{lo},{hi - 1})"
        expr = f"if({cond},{seg},{expr})"
    expr = f"if(lt(n,{offs[0]}),{_flt(gains[0])},{expr})"
    return expr


def _auto_exprs(a: dict, db_sum: float, tl_fps: Fraction) -> str:
    """aeval `exprs` value: one interpolation per channel applying
    (clip dB + track dB + clip automation + track automation) as a
    single pow(10,x/20) — the A3 gain contract in one expression, so
    every factor multiplies exactly once. `n` is the stream-local
    sample index at native rate; all keyframe positions land there
    via the single quantize point.

    Clip points are clip-local tl-frame offsets from `head_tl`; N3-A
    track points are ABSOLUTE timeline frames — the stream begins at
    (start_tl − head_tl), so a head-borrowed crossfade stream
    evaluates the lane curve at positions before the clip's own
    occupancy — the correct absolute-time reading."""
    terms = [_flt(db_sum)]
    pts = a["automation"]
    if pts:
        step = a.get("automation_interp") == "step"
        offs = [_q((a["head_tl"] + p["off_tl"]) * a["rate"] / tl_fps)
                for p in pts]
        terms.append(
            f"({_seg_expr(offs, [p['gain_db'] for p in pts], step)})")
    tpts = a.get("track_auto") or []
    if tpts:
        tstep = a.get("track_auto_interp") == "step"
        stream0 = a["start_tl"] - a["head_tl"]
        toffs = [_q((p["at_tl"] - stream0) * a["rate"] / tl_fps)
                 for p in tpts]
        terms.append(
            f"({_seg_expr(toffs, [p['gain_db'] for p in tpts], tstep)})")
    env = f"pow(10,({'+'.join(terms)})/20)"
    return f"val(0)*({env})|val(1)*({env})"


# ------------------------------------------------------------------
# C3 staged submix — bounded multi-stage export
#
# The single-pass composite emits one ``-i`` per UNIQUE source; on
# Windows the ~32k CreateProcess command-line limit caps that at
# ~750 sources even with ~40-char hardlink aliases. Staged mode splits
# the program into frame-exact windows each holding <= STAGE_MAX_INPUTS
# unique sources, renders each window to a LOSSLESS intermediate
# (ffv1 video + pcm_f32le audio in .mkv — no encode generation lost),
# then concatenates intermediates via the concat DEMUXER (a file list,
# not argv) into the single final encode. One limiter pass lives in
# the final stage so its 5 ms/50 ms state machine sees the whole
# program exactly as the single-pass path does.
#
# Stage-boundary exactness: every envelope anchor is stream-local in
# source units, so a window starting at frame F rewires each clip as
# (skip_tl, skip_src) — occupancy/timeline fields shift by -F, stream
# anchors shift by -skip. At fps values where a tl frame is not an
# integer number of samples (e.g. 29.97 → 1601.6), boundary rounding
# can differ by at most one audio sample — inaudible and documented.
# ------------------------------------------------------------------
STAGE_MAX_INPUTS = 200
_INTERMEDIATE_V = ("ffv1", "yuv420p")
_INTERMEDIATE_A = ("pcm_f32le", ".mkv")


def stage_windows(plan: dict, clip_paths: dict[str, str],
                  max_inputs: int | None = None,
                  max_frames: int | None = None
                  ) -> list[tuple[int, int]]:
    """Greedy (start, end) tl-frame windows with <= max_inputs unique
    sources each — and <= max_frames tl frames each when given (the
    I5 camera expression bound segments active-camera programs so no
    emitted table overflows its budget). Ends land on activity
    boundaries so windows stay as large as the input budget allows."""
    if max_inputs is None:
        max_inputs = STAGE_MAX_INPUTS
    tl_fps = Fraction(plan["fps_num"], plan["fps_den"])
    events: list[tuple[Fraction, Fraction, str]] = []
    # AVEP-4-I5 — matte-source-only clips consume stage inputs too.
    for c in plan["clips"] + (plan.get("matte_clips") or []):
        events.append((Fraction(c["start_frame"]),
                       Fraction(c["occ_end_frame"]),
                       clip_paths[c["clip_id"]]))
    for a in plan.get("audio_clips") or []:
        if a["embedded"]:
            s0 = a["start_tl"]
            e0 = s0 + a["dur_s"] * tl_fps
        else:
            s0 = a["start_tl"] - a["head_tl"]
            e0 = s0 + a["head_tl"] + a["extent_tl"]
        events.append((s0, e0, clip_paths[a["clip_id"]]))
    if not events:
        return []
    # Fractional event edges (non-integer tl fps) snap UP: a clip
    # starting at 119.88 first shows in frame 120 and one ending at
    # 119.88 still contributes frame 119 — ceil keeps every stage
    # boundary on a whole frame and tiles the program exactly.
    bounds = sorted({_ceil(s) for s, _, _ in events} |
                    {_ceil(e) for _, e, _ in events})
    by_start = sorted(events)  # (s, e, path)
    prog = bounds[-1]
    stages: list[tuple[int, int]] = []
    F = Fraction(0)
    while F < prog:
        # unique sources EVER active inside [F, b): a source enters the
        # trial set when b passes its start and never leaves (the e > F
        # condition is fixed per stage) — one advancing pointer each.
        active: set[str] = set()
        M = F
        i = 0
        for b in bounds:
            if b <= F:
                continue
            while i < len(by_start) and by_start[i][0] < b:
                s, e, p = by_start[i]
                if e > F:
                    active.add(p)
                i += 1
            if len(active) > max_inputs:
                if M > F:
                    break
                raise ValueError(
                    f"{len(active)} unique sources overlap at one "
                    f"position — exceeds the {max_inputs}-input stage "
                    "capacity")
            M = b
        if M <= F:
            M = F + 1  # degenerate single-frame window; cannot be empty
        if max_frames is not None and M - F > max_frames:
            # Frame-count cap (I5 camera table bound): the window
            # shrinks to a whole-frame boundary; the next stage picks
            # up exactly where this one ends — no overlap, no gap.
            M = F + max_frames
        stages.append((int(F), int(M)))
        F = Fraction(M)
    return stages


def stage_subplan(plan: dict, F: int, M: int) -> dict:
    """The [F, M) tl-frame window as an independent plan — every
    timeline-anchored field rebased to stage origin, every stream-local
    anchor rebased by the trimmed source prefix."""
    tl_fps = Fraction(plan["fps_num"], plan["fps_den"])
    Ff, Mf = Fraction(F), Fraction(M)
    clips: list[dict[str, Any]] = []
    matte_clips: list[dict[str, Any]] = []
    # AVEP-4-I5 — matte-source-only entries rebase identically: a
    # layer in the window sampling a source that crosses the boundary
    # sees the identical evaluated stream (occupancy clipped to the
    # window, stream anchors shifted by the skip).
    for c in plan["clips"] + (plan.get("matte_clips") or []):
        s, e = Fraction(c["start_frame"]), Fraction(c["occ_end_frame"])
        if e <= Ff or s >= Mf:
            continue
        skip = max(Ff - s, Fraction(0))
        take = min(e, Mf) - max(s, Ff)
        extent = e - s  # occupancy in tl frames
        src_per_tl = c["dur_s"] / extent if extent else Fraction(0)
        nc = dict(c)
        nc["in_s"] = c["in_s"] + skip * src_per_tl
        nc["dur_s"] = take * src_per_tl
        nc["start_frame"] = int(max(s, Ff) - Ff)
        nc["occ_end_frame"] = int(min(e, Mf) - Ff)
        nc["tl_start_s"] = (max(s, Ff) - Ff) / tl_fps
        nc["tl_end_s"] = (min(e, Mf) - Ff) / tl_fps
        # I6 — clip-local animation frame at this stage's stream
        # position 0 = consumed clip-local frames (integer tl frames).
        nc["anim_cf0"] = int(c.get("anim_cf0") or 0) + int(skip)
        if c.get("matte_only"):
            matte_clips.append(nc)
        else:
            clips.append(nc)
    audio: list[dict[str, Any]] = []
    for a in plan.get("audio_clips") or []:
        na = dict(a)
        if a["embedded"]:
            s = a["start_tl"]
            ext = a["dur_s"] * tl_fps
            e = s + ext
            if e <= Ff or s >= Mf:
                continue
            skip = max(Ff - s, Fraction(0))
            take = min(e, Mf) - max(s, Ff)
            rate_s = a["dur_s"] / ext if ext else Fraction(0)
            na["in_s"] = a["in_s"] + skip * rate_s
            na["dur_s"] = take * rate_s
            na["start_tl"] = s - Ff
            na["tl_start_s"] = na["start_tl"] / tl_fps
            na["tl_end_s"] = na["tl_start_s"] + take / tl_fps
            na["track_auto"] = [{**p, "at_tl": p["at_tl"] - Ff}
                                for p in a["track_auto"]]
            audio.append(na)
            continue
        s0 = a["start_tl"] - a["head_tl"]          # stream start (tl)
        e0 = s0 + a["head_tl"] + a["extent_tl"]    # stream end (tl)
        if e0 <= Ff or s0 >= Mf:
            continue
        skip_tl = max(Ff - s0, Fraction(0))
        take_tl = min(e0, Mf) - max(Ff, s0)
        skip_src = _q(skip_tl * a["rate"] / tl_fps)
        take_src = _q(take_tl * a["rate"] / tl_fps)
        # Keep the FULL original stream segment and every stream-local
        # anchor (head_src, extent_src, fades, xf.off, automation offs)
        # untouched — afade/aeval anchors are stream positions and must
        # never go negative when an envelope crosses the boundary.
        # `_lane_chain` appends a post-envelope atrim that cuts the
        # [skip_src, skip_src+take_src) window out of the rendered
        # stream — bit-identical envelope state to the single pass.
        na["stage_skip_src"] = skip_src
        na["stage_end_src"] = skip_src + take_src
        na["start_tl"] = a["start_tl"] - Ff
        na["track_auto"] = [{**p, "at_tl": p["at_tl"] - Ff}
                            for p in a["track_auto"]]
        audio.append(na)
    clips.sort(key=lambda c: (c["track_position"], c["tl_start_s"],
                              c["clip_id"]))
    return {"clips": clips, "audio_clips": audio,
            "program_frames": Mf - Ff,
            "fps_num": plan["fps_num"], "fps_den": plan["fps_den"],
            # I5 — the stage renders [F, M) but evaluates on the
            # absolute timeline domain: the full-program camera
            # context/evaluation travel unchanged, and the origin
            # rebases every emitted table key (N+origin → absolute
            # tl frame). Follow windows reconstruct identically —
            # no EMA/dead-zone/hold reset at the boundary.
            "paths": plan.get("paths"),
            "camera_ctx": plan.get("camera_ctx"),
            "camera_eval": plan.get("camera_eval"),
            "mask_tracks": plan.get("mask_tracks"),
            "matte_clips": matte_clips,
            "tl_frame_origin": F}


def build_stage_argv(ffmpeg: str, plan: dict, paths: dict[str, str],
                     canvas: dict, out_path: str,
                     script_path: str,
                     mask_paths: dict[str, str] | None = None
                     ) -> tuple[list[str], str]:
    """Intermediate render: same composite graph minus the limiter —
    ffv1 + pcm_f32le, lossless."""
    argv, graph = build_composite_argv(
        ffmpeg, plan, paths, canvas, crf=0, out_path=out_path,
        encoder="ffv1", script_path=script_path, limiter=False,
        audio_codec="pcm_f32le", mask_paths=mask_paths)
    return argv, graph


def build_final_argv(ffmpeg: str, list_path: str, dur_s: float,
                     out_path: str, encoder: str, crf: int,
                     has_audio: bool, limiter: bool = True) -> list[str]:
    """Concat intermediates (file list — argv stays bounded at ANY
    stage count) into the single final encode. The ONE limiter pass
    lives here so its state machine sees the whole program."""
    argv = [ffmpeg, "-y", "-hide_banner", "-v", "error",
            "-f", "concat", "-safe", "0", "-i", list_path]
    if has_audio:
        filt = ("alimiter=limit=0.95:attack=5:release=50:"
                "level=0:latency=1" if limiter else "anull")
        argv += ["-filter_complex", f"[0:a]{filt}[a]",
                 "-map", "0:v", "-map", "[a]",
                 "-c:a", "aac", "-b:a", "160k", "-ar", str(AUDIO_RATE)]
    else:
        argv += ["-map", "0:v"]
    argv += ["-c:v", encoder, "-preset", "fast", "-crf", str(crf),
             "-pix_fmt", "yuv420p", "-movflags", "+faststart",
             "-t", _flt(dur_s), out_path]
    return argv


def build_copy_argv(ffmpeg: str, list_path: str, out_path: str) -> list[str]:
    return [ffmpeg, "-y", "-hide_banner", "-v", "error",
            "-f", "concat", "-safe", "0", "-i", list_path,
            "-c", "copy", out_path]


def concat_list(paths: list[str]) -> str:
    """Concat-demuxer list. CAS paths are sha-addressed (hex), so no
    quoting tricks can appear — escape ' anyway per the format."""
    lines = []
    for p in paths:
        esc = p.replace("\\", "/").replace("'", "'\\''")
        lines.append(f"file '{esc}'")
    return "\n".join(lines) + "\n"


def build_encode_argv(ffmpeg: str, segments: list[dict],
                      target: dict, crf: int, out_path: str,
                      encoder: str = "libx264",
                      script_path: str | None = None):
    """One-pass filter_complex export. Each segment:
      [i:v] trim→setpts→scale(fit)→pad→setsar→fps  [i:a|anull] atrim→aformat
    then concat v=1 a=(0|1).

    `segments` items: {path, in_s, dur_s, has_audio}. Trims arrive as
    SECONDS computed from exact source-frame rationals — trim filter
    takes start/end times so the cut is frame-precise.

    N3-D argv bound: ``-i`` inputs are deduplicated by resolved path —
    segments split from one source share ONE input and fan out via
    split/asplit, so input count is bounded by unique sources. With
    ``script_path`` the graph is returned for the caller to write to
    the job work dir and ``-/filter_complex`` replaces the inline
    graph (Windows' ~32k command-line limit fails large timelines
    otherwise; ``-filter_complex_script`` was removed in FFmpeg 8.0).
    Remaining bound: segments without audio still add one anullsrc
    lavfi input each — bounded by the silent-segment count.
    Returns the argv list, or ``(argv, script_text)`` when
    ``script_path`` is set.
    """
    n = len(segments)
    any_audio = any(s["has_audio"] for s in segments)
    need: dict[str, dict[str, int]] = {}
    for s in segments:
        u = need.setdefault(s["path"], {"v": 0, "a": 0})
        u["v"] += 1
        if s["has_audio"]:
            u["a"] += 1
    inputs = list(need)
    uidx = {p: i for i, p in enumerate(inputs)}
    argv = [ffmpeg, "-y", "-hide_banner", "-v", "error"]
    for p in inputs:
        argv += ["-i", p]
    silent_inputs: dict[int, int] = {}  # segment idx -> lavfi input idx
    if any_audio:
        for i, s in enumerate(segments):
            if not s["has_audio"]:
                idx = len(inputs) + len(silent_inputs)
                silent_inputs[i] = idx
                argv += ["-f", "lavfi", "-t", _flt(s["dur_s"]),
                         "-i", "anullsrc=r=48000:cl=stereo"]
    vc: dict[str, int] = {p: 0 for p in inputs}
    ac: dict[str, int] = {p: 0 for p in inputs}
    parts: list[str] = []
    for p in inputs:
        i, u = uidx[p], need[p]
        if u["v"] > 1:
            parts.append(f"[{i}:v]split={u['v']}" + "".join(
                f"[sv{i}_{k}]" for k in range(u["v"])))
        if u["a"] > 1:
            parts.append(f"[{i}:a]asplit={u['a']}" + "".join(
                f"[sa{i}_{k}]" for k in range(u["a"])))
    for i, s in enumerate(segments):
        p = s["path"]
        u = need[p]
        if u["v"] == 1:
            v_in = f"{uidx[p]}:v"
        else:
            v_in = f"sv{uidx[p]}_{vc[p]}"; vc[p] += 1
        end = s["in_s"] + s["dur_s"]
        parts.append(
            f"[{v_in}]trim=start={_flt(s['in_s'])}:end={_flt(end)},"
            f"setpts=PTS-STARTPTS,"
            f"scale=w={target['width']}:h={target['height']}:"
            f"force_original_aspect_ratio=decrease,"
            f"pad={target['width']}:{target['height']}:(ow-iw)/2:(oh-ih)/2,"
            f"setsar=1,fps={target['fps_num']}/{target['fps_den']}[v{i}]")
        if any_audio:
            if i in silent_inputs:
                a_in = f"{silent_inputs[i]}:a"
            elif u["a"] == 1:
                a_in = f"{uidx[p]}:a"
            else:
                a_in = f"sa{uidx[p]}_{ac[p]}"; ac[p] += 1
            parts.append(
                f"[{a_in}]atrim=0:{_flt(s['dur_s'])},asetpts=PTS-STARTPTS,"
                f"aformat=sample_rates=48000:channel_layouts=stereo[a{i}]")
    if any_audio:
        pair = "".join(f"[v{i}][a{i}]" for i in range(n))
        parts.append(f"{pair}concat=n={n}:v=1:a=1[v][a]")
    else:
        vin = "".join(f"[v{i}]" for i in range(n))
        parts.append(f"{vin}concat=n={n}:v=1:a=0[v]")
    graph = ";".join(parts)
    if script_path is not None:
        argv += ["-/filter_complex", script_path]
    else:
        argv += ["-filter_complex", graph]
    argv += ["-map", "[v]"]
    if any_audio:
        argv += ["-map", "[a]"]
    argv += ["-c:v", encoder, "-preset", "fast", "-crf", str(crf),
             "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    if any_audio:
        argv += ["-c:a", "aac", "-b:a", "160k"]
    argv += [out_path]
    if script_path is not None:
        return argv, graph
    return argv
