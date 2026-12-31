"""AVEP-1-I6 — committed animation renders into exported video.

Layer 1: anim_render planner semantics — channel parsing, eval-at
(boundary semantics incl. exact-rational source_content), fitted
geometry parity, expression generation, refusal paths, IA-R04
byte-identical neutrality. Deterministic, no ffmpeg.

Layer 2: v1/v2 document selection — a committed-animation clip forces
ade-edl/2 (the composite path is the only render path for animation).

Layer 3: real-ffmpeg renders — the committed animation state is asserted
on DECODED OUTPUT FRAMES (position, scale, rotation, reflection,
opacity, interpolation modes, domain mapping, lifecycle continuity,
audio preservation, compositing order). Skips when binaries aren't
staged or PyAV isn't importable.

Layer 4 (AVEP-1-I6-Q): rendered lifecycle continuity (split / move /
clip + project duplication / undo / redo / backup restoration),
simultaneous multi-channel animation, actual staged-render continuity,
objective A/V event synchronization, N3 automation gain in a
transformed export, and deterministic animated-export cancellation.
"""
import json
import math
import subprocess
import time
import zipfile
from array import array
from fractions import Fraction
from pathlib import Path

import pytest

from tests.conftest import make_project, wait_for_job
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _tl, _detail, _insert, _video
from tests.test_c5b_export import (_synth, _cas_video, media_tools,
                                   dev_ffmpeg)
from tests.test_n1a_tracks import _track
from tests.test_n1d_composite import _v2, _v2clip, _trk
from app.domain import animation as A
from app.domain import anim_render as ar
from app.domain import anim_store
from app.domain import timeline_export as tx
from app.domain.media import engine, supervise

CANVAS_720 = {"width": 1280, "height": 720, "fps_num": 24, "fps_den": 1}
FPS24 = Fraction(24)


def _chan(param, *, domain="clip_local", enabled=True, static=None,
          origin=0, keys=(), ch_id=None):
    return {"id": ch_id or f"ch-{param}", "param": param,
            "time_domain": domain, "enabled": enabled,
            "static_value": static, "origin_tl_frames": origin,
            "keys": [dict(k, id=k.get("id", f"k{i}"))
                     for i, k in enumerate(keys)]}


def _plan_clip(anim=None, *, start=0, occ=48, in_f=0, sfps=(24, 1),
               w=160, h=120, cf0=0, cid="c1"):
    """A composite_plan video entry the way composite_plan builds it."""
    return {"clip_id": cid, "sha256": "ab" * 32, "track_position": 0,
            "muted": False, "start_frame": start, "occ_end_frame": occ,
            "tl_start_s": Fraction(start, 24),
            "tl_end_s": Fraction(occ, 24),
            "in_s": Fraction(in_f, 24), "dur_s": Fraction(occ, 24),
            "has_audio": False, "animation": anim,
            "in_frame": in_f, "src_fps_num": sfps[0],
            "src_fps_den": sfps[1], "src_w": w, "src_h": h,
            "anim_cf0": cf0}


# ─────────────────────────── Layer 1 — planner ─────────────────────


class TestFitDims:
    def test_tighter_axis_fixed_and_half_away_rounding(self):
        # Verified against ffmpeg scale=...:decrease output during I6
        # exploration — the same fit the legacy chain's scale filter
        # produces, replicated in the planner.
        assert ar.fit_dims(100, 100, 1280, 720) == (720, 720)
        # 161·120=19320 < 121·160=19360 → height-bound:
        # FW = round-half-away(720/120·161/121... i.e. 120·161/121)=160
        assert ar.fit_dims(161, 121, 160, 120) == (160, 120)
        assert ar.fit_dims(832, 480, 1280, 720) == (1248, 720)
        assert ar.fit_dims(640, 480, 1280, 720) == (960, 720)
        assert ar.fit_dims(160, 120, 160, 120) == (160, 120)

    def test_degenerate_source_refuses(self):
        with pytest.raises(ValueError, match="measurable"):
            ar.fit_dims(0, 120, 160, 120)


class TestParsing:
    def test_unknown_and_duplicate_params_refuse(self):
        with pytest.raises(ValueError, match="unknown parameter"):
            ar.parse_channels(
                {"channels": [_chan("bogus", keys=[])]}, "c")
        with pytest.raises(ValueError, match="duplicate"):
            ar.parse_channels(
                {"channels": [_chan("pos_x"), _chan("pos_x",
                                                   ch_id="c2")]}, "c")

    def test_malformed_channel_refuses(self):
        with pytest.raises(ValueError, match="malformed|frame"):
            ar.parse_channels(
                {"channels": [{"param": "pos_x",
                               "keys": [{"frame": "x"}]}]}, "c")

    def test_eval_at_integer_matches_canonical_evaluate(self):
        ch = A.channel_from_json(_chan(
            "pos_x", keys=[{"frame": 0, "value": 0, "interp": "linear"},
                           {"frame": 10, "value": 10,
                            "interp": "ease_in_out"},
                           {"frame": 20, "value": 4,
                            "interp": "hold"}]))
        for f in (-5, 0, 3, 10, 15, 20, 99):
            assert ar.eval_at(ch, f) == A.evaluate(ch, f)

    def test_eval_at_fractional_uses_real_position(self):
        """The render boundary evaluates the canonical segment at the
        exact rational position — never quantized (documented I6
        render-boundary rule; integral positions equal evaluate())."""
        ch = A.channel_from_json(_chan(
            "pos_x", keys=[{"frame": 0, "value": 0, "interp": "linear"},
                           {"frame": 10, "value": 10,
                            "interp": "linear"}]))
        assert ar.eval_at(ch, Fraction(5, 2)) == 2.5
        assert ar.eval_at(ch, Fraction(0)) == 0
        # hold keeps the left value at any real position
        ch2 = A.channel_from_json(_chan(
            "pos_x", keys=[{"frame": 0, "value": 7, "interp": "hold"},
                           {"frame": 10, "value": 9,
                            "interp": "linear"}]))
        assert ar.eval_at(ch2, Fraction(9, 1)) == 7


class TestSpecGeneration:
    def test_no_animation_and_empty_channels_are_legacy(self):
        assert ar.clip_chain(_plan_clip(None), CANVAS_720, FPS24) is None
        assert ar.clip_chain(
            _plan_clip({"version": 1, "channels": []}), CANVAS_720,
            FPS24) is None

    def test_all_neutral_channels_are_legacy(self):
        anim = {"channels": [
            _chan("pos_x", keys=[{"frame": 0, "value": 0.0,
                                  "interp": "hold"}]),
            _chan("opacity", static=1.0),
            _chan("anchor_x", static=0.5)]}
        assert ar.clip_chain(_plan_clip(anim), CANVAS_720, FPS24) is None

    def test_static_opacity_only_uses_colorchannelmixer(self):
        chain = ar.clip_chain(
            _plan_clip({"channels": [_chan("opacity", static=0.5)]}),
            CANVAS_720, FPS24)
        assert "colorchannelmixer=aa=0.5" in chain
        assert "geq" not in chain

    def test_animated_opacity_only_uses_single_plane_geq(self):
        anim = {"channels": [_chan("opacity", keys=[
            {"frame": 0, "value": 1.0, "interp": "linear"},
            {"frame": 48, "value": 0.0, "interp": "linear"}])]}
        chain = ar.clip_chain(_plan_clip(anim), CANVAS_720, FPS24)
        assert "a='alpha(X,Y)*" in chain
        assert "r='r(X,Y)'" in chain  # rgb passthrough — no remap exprs
        assert "(80+" not in chain  # no inverse-affine terms

    def test_static_transform_uses_full_geq_and_folded_constants(self):
        anim = {"channels": [_chan("pos_x", static=40.0)]}
        chain = ar.clip_chain(_plan_clip(anim), CANVAS_720, FPS24)
        assert "geq=r='r(" in chain
        assert "format=rgba" in chain and "pad=1280:720" in chain
        # src 160x120 into 1280x720: 160·720=115200 < 120·1280=153600
        # → height-bound: FH=720, FW=round(720·160/120)=960 → centered
        # at (160, 0).
        assert "scale=w=960:h=720" in chain
        assert "pad=1280:720:160:0" in chain

    def test_linear_channel_expr_shape_and_constants(self):
        anim = {"channels": [_chan("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 48, "value": 96.0, "interp": "linear"}])]}
        chain = ar.clip_chain(_plan_clip(anim), CANVAS_720, FPS24)
        assert "if(lte(N,0),0,if(lt(N,48)" in chain
        assert "/48)" in chain

    def test_origin_shifts_the_evaluated_frame(self):
        anim = {"channels": [_chan("pos_x", origin=10, keys=[
            {"frame": 10, "value": 0.0, "interp": "linear"},
            {"frame": 58, "value": 96.0, "interp": "linear"}])]}
        chain = ar.clip_chain(_plan_clip(anim), CANVAS_720, FPS24)
        # stored frame = cf − origin → f expr is (N-(10))
        assert "(N-(10))" in chain

    def test_staged_clip_local_offset_cf0(self):
        anim = {"channels": [_chan("pos_x", keys=[
            {"frame": 40, "value": 0.0, "interp": "linear"},
            {"frame": 88, "value": 96.0, "interp": "linear"}])]}
        chain = ar.clip_chain(_plan_clip(anim, cf0=40), CANVAS_720,
                              FPS24)
        assert "((N+40)-(0))" not in chain  # clean offset, not nested 0
        assert "(N+40)" in chain

    def test_source_content_exact_rational_expr(self):
        anim = {"channels": [_chan(
            "pos_x", domain="source_content", keys=[
                {"frame": 0, "value": 0.0, "interp": "linear"},
                {"frame": 60, "value": 90.0, "interp": "linear"}])]}
        # 30fps source on a 24fps timeline → sf = in + cf·5/4
        chain = ar.clip_chain(_plan_clip(anim, sfps=(30, 1)),
                              CANVAS_720, FPS24)
        assert "N*5/4" in chain

    def test_reserved_domain_contributes_static_only(self):
        anim = {"channels": [_chan(
            "pos_x", domain="normalized", static=12.0, keys=[
                {"frame": 0, "value": 99.0, "interp": "linear"},
                {"frame": 48, "value": 0.0, "interp": "linear"}])]}
        chain = ar.clip_chain(_plan_clip(anim), CANVAS_720, FPS24)
        assert "99" not in chain and "if(lt" not in chain
        assert "12" in chain  # static value folded into the expr

    def test_disabled_channel_contributes_static(self):
        anim = {"channels": [_chan("opacity", enabled=False,
                                   static=0.25, keys=[
            {"frame": 0, "value": 1.0, "interp": "linear"},
            {"frame": 48, "value": 0.0, "interp": "linear"}])]}
        chain = ar.clip_chain(_plan_clip(anim), CANVAS_720, FPS24)
        assert "colorchannelmixer=aa=0.25" in chain

    def test_expression_budget_refuses(self, monkeypatch):
        anim = {"channels": [_chan("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 48, "value": 96.0, "interp": "linear"}])]}
        monkeypatch.setattr(ar, "EXPR_BUDGET", 16)
        with pytest.raises(ValueError, match="render bound"):
            ar.clip_anim_spec(_plan_clip(anim), CANVAS_720, FPS24)


class TestRefusals:
    def test_static_zero_scale_refuses(self):
        c = _plan_clip({"channels": [_chan("scale_x", static=0.0)]})
        with pytest.raises(ValueError, match="scale_x is zero"):
            ar.check_clip_renderable(c, FPS24)

    def test_animated_scale_landing_on_zero_refuses_at_frame(self):
        anim = {"channels": [_chan("scale_x", keys=[
            {"frame": 0, "value": 1.0, "interp": "linear"},
            {"frame": 10, "value": -1.0, "interp": "linear"}])]}
        c = _plan_clip(anim, occ=48)
        with pytest.raises(ValueError,
                           match="scale_x evaluates to zero at "
                                 "clip-local frame 5"):
            ar.check_clip_renderable(c, FPS24)

    def test_scale_crossing_zero_between_frames_is_legal(self):
        # 1 → -0.5 over 3 frames: 1, 0.5, 0, wait — use keys where no
        # integer frame lands exactly on 0: (0,1) (3,-0.5): cf=2 →
        # 1 + (2/3)(-1.5) = 0 → bad example; use (0,1) (3,-1):
        # cf1=0.33, cf2=-0.33 — no exact zero → legal.
        anim = {"channels": [_chan("scale_x", keys=[
            {"frame": 0, "value": 1.0, "interp": "linear"},
            {"frame": 3, "value": -1.0, "interp": "linear"}])]}
        ar.check_clip_renderable(_plan_clip(anim, occ=48), FPS24)

    def test_zero_scale_outside_occupancy_is_legal(self):
        # Keys evaluate to zero at stored frame 5 but the clip occupies
        # cf 0..3 only → nothing rendered hits the collapse.
        anim = {"channels": [_chan("scale_x", keys=[
            {"frame": 0, "value": 1.0, "interp": "linear"},
            {"frame": 10, "value": -1.0, "interp": "linear"}])]}
        ar.check_clip_renderable(_plan_clip(anim, occ=4), FPS24)

    def test_degenerate_fitted_refuses(self):
        c = _plan_clip({"channels": [_chan("pos_x", static=1.0)]},
                       w=0, h=0)
        with pytest.raises(ValueError, match="measurable"):
            ar.clip_anim_spec(c, CANVAS_720, FPS24)


class TestPlanIntegration:
    def test_plan_carries_animation_fields_and_checks(self):
        clips = [_v2clip("c1")]
        clips[0]["animation"] = {"channels": [_chan("scale_y",
                                                   static=0.0)]}
        with pytest.raises(ValueError, match="scale_y is zero"):
            tx.composite_plan(_v2(clips), {"c1": {}})

    def test_plan_entry_shape(self):
        clips = [_v2clip("c1")]
        clips[0]["animation"] = {"version": 1, "channels": []}
        plan = tx.composite_plan(_v2(clips), {"c1": {}})
        e = plan["clips"][0]
        assert e["animation"] == clips[0]["animation"]
        assert e["in_frame"] == 0 and e["anim_cf0"] == 0
        assert (e["src_fps_num"], e["src_fps_den"]) == (24, 1)
        assert (e["src_w"], e["src_h"]) == (832, 480)

    def test_neutral_animation_is_byte_identical_argv(self):
        """IA-R04: a clip whose channels all resolve neutral emits the
        byte-identical argv of an un-animated clip."""
        plain = tx.composite_plan(_v2([_v2clip("c1")]), {"c1": {}})
        clips = [_v2clip("c1")]
        clips[0]["animation"] = {"channels": [
            _chan("pos_x", keys=[{"frame": 0, "value": 0.0,
                                  "interp": "hold"}]),
            _chan("opacity", static=1.0)]}
        anim_plan = tx.composite_plan(_v2(clips), {"c1": {}})
        canvas = tx.composite_canvas(anim_plan, "720p", {})
        a = tx.build_composite_argv("ff", anim_plan, {"c1": "/cas/a"},
                                    canvas, 23, "/o.mp4")
        b = tx.build_composite_argv("ff", plain, {"c1": "/cas/a"},
                                    canvas, 23, "/o.mp4")
        assert a == b

    def test_animated_clip_uses_geq_and_origin_overlay(self):
        clips = [_v2clip("c1")]
        clips[0]["animation"] = {"channels": [_chan("pos_x",
                                                  static=40.0)]}
        plan = tx.composite_plan(_v2(clips), {"c1": {}})
        canvas = tx.composite_canvas(plan, "720p", {})
        argv = tx.build_composite_argv("ff", plan, {"c1": "/cas/a"},
                                       canvas, 23, "/o.mp4")
        fc = argv[argv.index("-filter_complex") + 1]
        assert "geq=r=" in fc
        assert "overlay=x=0:y=0:eof_action=pass" in fc
        assert "(main_w-overlay_w)/2" not in fc

    def test_stage_subplan_rebases_anim_cf0(self):
        clips = [_v2clip("c1", start=0, extent=(72, 1))]
        clips[0]["animation"] = {"channels": [_chan("pos_x",
                                                  static=40.0)]}
        plan = tx.composite_plan(_v2(clips), {"c1": {}})
        sub = tx.stage_subplan(plan, 24, 48)
        assert sub["clips"][0]["anim_cf0"] == 24
        # first-stage subplan keeps cf0 = 0
        sub0 = tx.stage_subplan(plan, 0, 24)
        assert sub0["clips"][0]["anim_cf0"] == 0
        # and the generated expression carries the stage offset
        chain = ar.clip_chain(sub["clips"][0],
                              {"width": 1280, "height": 720}, FPS24)
        assert chain is not None


# ───────────── Layer 2 — document selection ────────────────────────


def test_animated_clip_forces_v2_document(client):
    """A committed-animation clip on a v1-eligible layout must NOT
    serialize as ade-edl/1 (which has no animation field and would
    silently render neutral) — the export pins ade-edl/2."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    _insert_cas_free(client, pid, t["id"])
    cid = _detail(client, pid, t["id"])["clips"][0]["id"]
    _set_anim(client, cid, {"channels": [
        {"id": "ch-p", "param": "pos_x", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "k0", "frame": 0, "value": 0.0,
                   "interp": "linear"},
                  {"id": "k1", "frame": 24, "value": 24.0,
                   "interp": "linear"}]}]})
    p = _preview(client, pid, "timeline.export",
                 {"timeline_id": t["id"]})
    rt = p["resolved_timeline"]
    r = _commit(client, pid, "timeline.export",
                {"timeline_id": t["id"],
                 "expected_timeline": {"id": t["id"],
                                       "revision": rt["revision"]},
                 "expected_edl_sha": rt["edl_sha256"]})
    job = wait_for_job(client, pid, r["job_id"])
    with client.app.state.session_factory() as s:
        from app.db.models import GenerationJob
        req = s.get(GenerationJob, r["job_id"]).request_json
    assert req["edl"]["format"] == "ade-edl/2"
    assert req["edl"]["clips"][0]["animation"]["channels"]


def _set_anim(client, clip_id, state):
    """Write a clip's animation state via the internal service (the
    governed I3 surface's backend — mirrors the I2 test convention)."""
    with client.app.state.session_factory() as s:
        from app.db.models import TimelineClip
        clip = s.get(TimelineClip, clip_id)
        anim_store.set_clip_animation(s, clip, state)
        s.commit()


def _insert_cas_free(client, pid, tid):
    """Insert a synthetic-asset clip (no real bytes) via commands."""
    _commit(client, pid, "timeline.clip.insert",
            {"timeline_id": tid, "asset_id": _video(client, pid)["id"]})


# ─────────────────────── Layer 3 — real renders ────────────────────


def _frame(path: Path, n: int):
    """Nth decoded frame as a PIL RGB image."""
    av = pytest.importorskip("av")
    with av.open(str(path)) as c:
        for i, f in enumerate(c.decode(video=0)):
            if i == n:
                return f.to_image().convert("RGB")
    raise AssertionError(f"decoded output has no frame {n}")


def _px(img, x, y):
    return img.getpixel((x, y))


def _is_red(p):
    r, g, b = p
    return r > 110 and r > g + 60 and r > b + 60


def _is_green(p):
    r, g, b = p
    return g > 90 and g > r + 40 and g > b + 40


def _is_blue(p):
    r, g, b = p
    return b > 90 and b > r + 40 and b > g + 40


def _is_dark(p):
    return max(p) < 80


def _quarters(ffmpeg: str, path: Path, *, dur=2.0, size="160x120",
              rate=24, audio=False) -> Path:
    """Asymmetric quadrant fixture: TL red, TR green, BL blue, BR dark
    — rotations/reflections/positions decode unambiguously."""
    enc = tx.h264_encoder(ffmpeg, supervise.run)
    w, h = (int(x) for x in size.split("x"))
    hw, hh = w // 2, h // 2
    filt = (f"color=c=0x202020:s={size}:r={rate}:d={dur},"
            f"drawbox=x=0:y=0:w={hw}:h={hh}:c=red:t=fill,"
            f"drawbox=x={hw}:y=0:w={hw}:h={hh}:c=green:t=fill,"
            f"drawbox=x=0:y={hh}:w={hw}:h={hh}:c=blue:t=fill")
    args = ["-y", "-v", "error", "-f", "lavfi", "-i", filt]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:"
                 f"duration={dur}", "-c:a", "aac", "-shortest"]
    r = subprocess.run([ffmpeg, *args, "-c:v", enc, "-pix_fmt",
                        "yuv420p", str(path)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return path


def _qch(param, *, domain="clip_local", enabled=True, static=None,
         origin=0, keys=(), ch_id=None):
    return {"id": ch_id or f"ch-{param}", "param": param,
            "time_domain": domain, "enabled": enabled,
            "static_value": static, "origin_tl_frames": origin,
            "keys": [dict(k, id=k.get("id", f"k{i}"))
                     for i, k in enumerate(keys)]}


@pytest.mark.usefixtures("media_tools")
class TestRealAnimRender:
    """Decoded-frame assertions on real exported video. The canvas is
    the 'source' profile = the fixture's own 160x120 dims (fit is
    exact: FW=W, FH=H, base=(0,0)), so transform math lands on canvas
    coordinates directly. Quadrant centers: TL(40,30) TR(120,30)
    BL(40,90) BR(120,90)."""

    def _setup(self, client, dev_ffmpeg, tmp_path, *, dur=2.0,
               size="160x120", rate=24, audio=False):
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        v1 = _detail(client, pid, t["id"])["tracks"][0]["id"]
        src = _quarters(dev_ffmpeg, tmp_path / "q.mp4", dur=dur,
                        size=size, rate=rate, audio=audio)
        asset = _cas_video(client, pid, src, "q.mp4")
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t["id"], "asset_id": asset["id"]})
        cid = _detail(client, pid, t["id"])["clips"][0]["id"]
        return pid, t["id"], cid

    def _render(self, client, pid, tid, profile="source"):
        p = _preview(client, pid, "timeline.export",
                     {"timeline_id": tid, "profile": profile})
        rt = p["resolved_timeline"]
        r = _commit(client, pid, "timeline.export",
                    {"timeline_id": tid, "profile": profile,
                     "expected_timeline": {"id": tid,
                                           "revision": rt["revision"]},
                     "expected_edl_sha": rt["edl_sha256"]})
        job = wait_for_job(client, pid, r["job_id"], timeout=180)
        assert job["status"] == "succeeded", job.get("error")
        items = client.get(f"/api/projects/{pid}/assets"
                           ).json()["items"]
        out = next(a for a in items if a["origin"] == "rendered")
        return (Path(client.app.state.settings.data_dir) / out["uri"],
                r)

    # ---- I6-B: static transforms on decoded output ----

    def test_static_pos_shifts_image(self, client, dev_ffmpeg,
                                     tmp_path):
        """pos_x=+40 on a 160-wide canvas: red quadrant's right edge
        moves +40 — decoded pixels, not argv text."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("pos_x", static=40.0)]})
        out, _ = self._render(client, pid, tid)
        f = _frame(out, 0)
        assert _is_dark(_px(f, 10, 30))      # vacated left strip is black
        assert _is_red(_px(f, 50, 30))       # TL red shifted right
        assert _is_green(_px(f, 130, 30))    # TR green shifted right

    def test_static_half_scale_about_center(self, client, dev_ffmpeg,
                                            tmp_path):
        """sx=sy=0.5 about the center anchor: the 160x120 image
        occupies its center 80x60; corners render canvas black."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("scale_x", static=0.5), _qch("scale_y", static=0.5)]})
        out, _ = self._render(client, pid, tid)
        f = _frame(out, 0)
        assert _is_dark(_px(f, 10, 10))
        assert _is_red(_px(f, 60, 45))   # TL-red lands center-left-up
        assert _is_green(_px(f, 100, 45))

    def test_static_rotation_180_swaps_quadrants(self, client,
                                                 dev_ffmpeg, tmp_path):
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("rotation_deg", static=180.0)]})
        out, _ = self._render(client, pid, tid)
        f = _frame(out, 0)
        assert _is_dark(_px(f, 40, 30))       # old TL now empty
        assert _is_red(_px(f, 120, 90))       # TL red → BR
        assert _is_blue(_px(f, 120, 30))      # BL blue → TR

    def test_negative_scale_reflects(self, client, dev_ffmpeg,
                                   tmp_path):
        """sx=-1 mirrors horizontally — TL red lands at TR."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("scale_x",
                                                static=-1.0)]})
        out, _ = self._render(client, pid, tid)
        f = _frame(out, 0)
        assert _is_red(_px(f, 120, 30))
        assert _is_green(_px(f, 40, 30))

    def test_static_opacity_halves_over_black(self, client, dev_ffmpeg,
                                             tmp_path):
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("opacity",
                                                static=0.5)]})
        out, _ = self._render(client, pid, tid)
        f = _frame(out, 0)
        p = _px(f, 40, 30)
        assert 70 < int(p[0]) < 160 and int(p[1]) < 60 \
            and int(p[2]) < 60  # ~50% red over black

    def test_anchor_corner_scale_differs_from_center(self, client,
                                                     dev_ffmpeg,
                                                     tmp_path):
        """anchor=(0,0) + half scale shrinks toward the TL corner —
        TL red still covers its origin (unlike center-anchored)."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("anchor_x", static=0.0), _qch("anchor_y", static=0.0),
            _qch("scale_x", static=0.5), _qch("scale_y", static=0.5)]})
        out, _ = self._render(client, pid, tid)
        f = _frame(out, 0)
        assert _is_red(_px(f, 10, 10))
        assert _is_dark(_px(f, 40, 90))

    def test_combined_static_transform(self, client, dev_ffmpeg,
                                       tmp_path):
        """pos+rot+scale+opacity simultaneously — the affine composes
        as one matrix (sanity: non-default everything still renders)."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("pos_x", static=20.0), _qch("pos_y", static=10.0),
            _qch("scale_x", static=0.5), _qch("scale_y", static=0.5),
            _qch("rotation_deg", static=30.0),
            _qch("opacity", static=0.8)]})
        out, _ = self._render(client, pid, tid)
        meta = engine.probe(out)
        assert meta["ok"] and meta["frames"] == 48
        f = _frame(out, 0)
        # rotated+scaled about center → corners are canvas black
        assert _is_dark(_px(f, 2, 2)) and _is_dark(_px(f, 157, 117))

    # ---- I6-C: keyframed animation on decoded output ----

    def test_linear_pos_ramp_moves_across_frames(self, client,
                                               dev_ffmpeg, tmp_path):
        """pos_x linear 0→47px over 48f — frame N shows x-shift N."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 48, "value": 48.0, "interp": "linear"}])]})
        out, _ = self._render(client, pid, tid)
        f0 = _frame(out, 0)
        assert _is_red(_px(f0, 10, 30))            # pos 0 — TL intact
        f24 = _frame(out, 24)
        assert _is_dark(_px(f24, 10, 30))          # pos 24 — vacated
        assert _is_red(_px(f24, 94, 30))           # red spans [24,104)
        f47 = _frame(out, 47)
        assert _is_red(_px(f47, 117, 30))          # red spans [47,127)

    def test_hold_interp_steps_at_key_frame(self, client, dev_ffmpeg,
                                          tmp_path):
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "hold"},
            {"frame": 24, "value": 60.0, "interp": "linear"}])]})
        out, _ = self._render(client, pid, tid)
        f23 = _frame(out, 23)
        assert _is_red(_px(f23, 10, 30))      # still held at 0
        f24 = _frame(out, 24)
        assert _is_dark(_px(f24, 10, 30))     # jumped to 60
        assert _is_red(_px(f24, 100, 30))     # red spans [60,140)

    def test_ease_in_out_differs_from_linear_mid_segment(self, client,
                                                       dev_ffmpeg,
                                                       tmp_path):
        """eio at u=0.25 → 0.15625 → pos 15 (linear would give 24):
        pixel x=20 is red under eio, black under linear."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "ease_in_out"},
            {"frame": 48, "value": 96.0, "interp": "linear"}])]})
        out, _ = self._render(client, pid, tid)
        f12 = _frame(out, 12)
        assert _is_red(_px(f12, 20, 30))
        assert _is_dark(_px(f12, 5, 30))

    def test_opacity_fades_out(self, client, dev_ffmpeg, tmp_path):
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("opacity", keys=[
            {"frame": 0, "value": 1.0, "interp": "linear"},
            {"frame": 47, "value": 0.0, "interp": "linear"}])]})
        out, _ = self._render(client, pid, tid)
        f0 = _frame(out, 0)
        assert _is_red(_px(f0, 40, 30))
        f47 = _frame(out, 47)
        assert int(_px(f47, 40, 30)[0]) < 60  # ~fully transparent

    def test_rotation_ramp_on_source_content(self, client, dev_ffmpeg,
                                             tmp_path):
        """source_content keys at ALIGNED rate (24fps src on 24fps tl)
        — rotation 0→180 over the clip's source frames."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch(
            "rotation_deg", domain="source_content", keys=[
                {"frame": 0, "value": 0.0, "interp": "linear"},
                {"frame": 24, "value": 180.0, "interp": "linear"}])]})
        out, _ = self._render(client, pid, tid)
        assert _is_red(_px(_frame(out, 0), 40, 30))   # unrotated
        f24 = _frame(out, 24)
        assert _is_red(_px(f24, 120, 90))               # 180° swapped

    def test_source_content_nonaligned_rate(self, client, dev_ffmpeg,
                                          tmp_path):
        """30fps source on a 24fps timeline: source frame at cf is the
        exact rational cf·5/4 — keys land mid-clip correctly."""
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        v1 = _detail(client, pid, t["id"])["tracks"][0]["id"]
        src = _quarters(dev_ffmpeg, tmp_path / "q30.mp4", dur=2.0,
                        size="160x120", rate=30)
        asset = _cas_video(client, pid, src, "q30.mp4")
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t["id"], "asset_id": asset["id"]})
        cid = _detail(client, pid, t["id"])["clips"][0]["id"]
        _set_anim(client, cid, {"channels": [_qch(
            "pos_x", domain="source_content", keys=[
                {"frame": 0, "value": 0.0, "interp": "linear"},
                {"frame": 60, "value": 40.0, "interp": "linear"}])]})
        out, _ = self._render(client, pid, t["id"])
        # cf=48 → sf=60 → pos=40 at the last frame
        f_last = _frame(out, 47)   # 48 tl frames → last tl output
        assert _is_dark(_px(f_last, 10, 30)) or _is_dark(
            _px(f_last, 5, 30))
        assert _is_red(_px(f_last, 100, 30))  # red spans ≥[40,120)

    def test_clip_local_origin_offset(self, client, dev_ffmpeg,
                                    tmp_path):
        """origin −20: stored frame = cf + 20 → mid-ramp at cf 0."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch(
            "pos_x", origin=-20, keys=[
                {"frame": 0, "value": 0.0, "interp": "linear"},
                {"frame": 40, "value": 80.0, "interp": "linear"}])]})
        out, _ = self._render(client, pid, tid)
        f0 = _frame(out, 0)
        assert _is_dark(_px(f0, 10, 30))      # f=20 → pos 40 already
        assert _is_red(_px(f0, 100, 30))

    def test_disabled_channel_renders_its_static(self, client,
                                               dev_ffmpeg, tmp_path):
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch(
            "opacity", enabled=False, static=0.4, keys=[
                {"frame": 0, "value": 1.0, "interp": "linear"},
                {"frame": 48, "value": 0.0, "interp": "linear"}])]})
        out, _ = self._render(client, pid, tid)
        f = _frame(out, 20)
        p = _px(f, 40, 30)
        assert int(p[0]) < 120 and int(p[1]) < 50  # 0.4 red, keys off

    # ---- I6-D/E/F: composition, lifecycle, reliability ----

    def test_animated_overlay_composites_over_base(self, client,
                                                 dev_ffmpeg, tmp_path):
        """Animated clip on an overlay lane renders on top of the base
        lane — stacking order preserved with the transform applied."""
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        d = _detail(client, pid, t["id"])
        v1 = d["tracks"][0]["id"]
        o1 = _track(client, pid, t["id"], kind="overlay", name="O1")
        base = _quarters(dev_ffmpeg, tmp_path / "base.mp4", dur=2.0)
        over = _synth(dev_ffmpeg, tmp_path / "over.mp4", dur=2.0,
                      size="80x60", rate=24)
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t["id"],
                 "asset_id": _cas_video(client, pid, base,
                                        "base.mp4")["id"]})
        _commit(client, pid, "timeline.clip.place",
                {"timeline_id": t["id"], "track_id": o1["id"],
                 "asset_id": _cas_video(client, pid, over,
                                        "over.mp4")["id"],
                 "start_frames": 0})
        cid = next(c["id"] for c in _detail(client, pid, t["id"])
                   ["clips"] if c["track_id"] == o1["id"])
        _set_anim(client, cid, {"channels": [
            _qch("pos_x", static=30.0), _qch("opacity", static=0.85)]})
        out, _ = self._render(client, pid, t["id"])
        meta = engine.probe(out)
        assert meta["ok"] and meta["frames"] == 48
        f = _frame(out, 0)
        # overlay 80x60 → fits to 160x120 (covers canvas) then shifts
        # +30 → base shows only in the left [0,30) strip — its BL
        # blue quadrant still decodes there.
        assert _is_blue(_px(f, 10, 100))
        # shifted overlay content over the base — non-black
        p = _px(f, 95, 30)
        assert int(p[0]) + int(p[1]) + int(p[2]) > 60

    def test_two_animated_clips_both_render(self, client, dev_ffmpeg,
                                          tmp_path):
        """Independent channels per clip: top moves right, base flips
        horizontally — both apply in one render."""
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        d = _detail(client, pid, t["id"])
        v1 = d["tracks"][0]["id"]
        o1 = _track(client, pid, t["id"], kind="overlay", name="O1")
        base = _quarters(dev_ffmpeg, tmp_path / "b.mp4", dur=2.0)
        over = _quarters(dev_ffmpeg, tmp_path / "o.mp4", dur=2.0,
                         size="80x60")
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t["id"],
                 "asset_id": _cas_video(client, pid, base,
                                        "b.mp4")["id"]})
        _commit(client, pid, "timeline.clip.place",
                {"timeline_id": t["id"], "track_id": o1["id"],
                 "asset_id": _cas_video(client, pid, over,
                                        "o.mp4")["id"],
                 "start_frames": 0})
        cids = {c["id"]: c["track_id"] for c in
                _detail(client, pid, t["id"])["clips"]}
        for cid, tr in cids.items():
            if tr == v1:
                _set_anim(client, cid, {"channels": [_qch(
                    "scale_x", static=-1.0)]})
            else:
                _set_anim(client, cid, {"channels": [_qch(
                    "pos_x", static=40.0)]})
        out, _ = self._render(client, pid, t["id"])
        f = _frame(out, 0)
        # Overlay 80x60→fit 160x120 shifted +40 covers x∈[40,160):
        # its own TL red lands at [40+40, 120) → (80,30) red.
        assert _is_red(_px(f, 80, 30))
        # Base reflected: its TR green region mirrors into the visible
        # [0,40) strip → (20,30) green.
        assert _is_green(_px(f, 20, 30))

    def test_audio_survives_animation(self, client, dev_ffmpeg,
                                      tmp_path):
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path,
                                    audio=True)
        _set_anim(client, cid, {"channels": [
            _qch("pos_x", static=30.0)]})
        out, _ = self._render(client, pid, tid)
        meta = engine.probe(out)
        assert meta["ok"] and meta["audio"]
        assert abs(meta["duration_s"] - 2.0) < 0.05
        assert meta["frames"] == 48

    def test_hidden_lane_animation_renders_nothing(self, client,
                                                 dev_ffmpeg, tmp_path):
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        d = _detail(client, pid, t["id"])
        v1 = d["tracks"][0]["id"]
        hid = _track(client, pid, t["id"], kind="overlay", name="H")
        _commit(client, pid, "timeline.track.update",
                {"timeline_id": t["id"], "track_id": hid["id"],
                 "visible": False})
        base = _quarters(dev_ffmpeg, tmp_path / "b.mp4", dur=2.0)
        ghost = _quarters(dev_ffmpeg, tmp_path / "g.mp4", dur=2.0,
                          size="80x60")
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t["id"],
                 "asset_id": _cas_video(client, pid, base,
                                        "b.mp4")["id"]})
        _commit(client, pid, "timeline.clip.place",
                {"timeline_id": t["id"], "track_id": hid["id"],
                 "asset_id": _cas_video(client, pid, ghost,
                                        "g.mp4")["id"],
                 "start_frames": 0})
        cid = next(c["id"] for c in _detail(client, pid, t["id"])
                   ["clips"] if c["track_id"] == hid["id"])
        _set_anim(client, cid, {"channels": [
            _qch("opacity", static=1.0), _qch("pos_x", static=0.0),
            _qch("scale_x", static=0.5)]})
        out, _ = self._render(client, pid, t["id"])
        f = _frame(out, 0)
        # un-animated base only — hidden animated lane contributes
        # nothing (blue BL quadrant intact at its center)
        assert _is_blue(_px(f, 40, 90))

    def test_trimmed_clip_animation_anchors_clip_local(self, client,
                                                     dev_ffmpeg,
                                                     tmp_path):
        """clip-local keys anchor to the clip's timeline extent — a
        trim changes which source frames show but not the channel
        coordinate space (I6-F lifecycle continuity)."""
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        v1 = _detail(client, pid, t["id"])["tracks"][0]["id"]
        src = _quarters(dev_ffmpeg, tmp_path / "q.mp4", dur=2.0)
        asset = _cas_video(client, pid, src, "q.mp4")
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t["id"], "asset_id": asset["id"]})
        cid = _detail(client, pid, t["id"])["clips"][0]["id"]
        _commit(client, pid, "timeline.clip.trim",
                {"timeline_id": t["id"], "clip_id": cid,
                 "in_frame": 24})
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "hold"},
            {"frame": 12, "value": 40.0, "interp": "linear"}])]})
        out, _ = self._render(client, pid, t["id"])
        # clip is 24 tl frames; pos 0 holds through cf 12
        assert _is_red(_px(_frame(out, 0), 10, 30))
        f20 = _frame(out, 20)
        assert _is_dark(_px(f20, 10, 30))

    def test_zero_scale_job_fails_honestly(self, client, dev_ffmpeg,
                                         tmp_path):
        """A committed collapse refuses at plan time — the job fails
        with a clear message, no partial output."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("scale_y", keys=[
            {"frame": 0, "value": 1.0, "interp": "linear"},
            {"frame": 20, "value": -1.0, "interp": "linear"}])]})
        p = _preview(client, pid, "timeline.export",
                     {"timeline_id": tid, "profile": "source"})
        rt = p["resolved_timeline"]
        r = _commit(client, pid, "timeline.export",
                    {"timeline_id": tid, "profile": "source",
                     "expected_timeline": {"id": tid,
                                           "revision": rt["revision"]},
                     "expected_edl_sha": rt["edl_sha256"]})
        job = wait_for_job(client, pid, r["job_id"], timeout=120)
        assert job["status"] == "failed"
        assert "zero" in (job.get("error") or "")
        items = client.get(f"/api/projects/{pid}/assets"
                           ).json()["items"]
        assert not any(a["origin"] == "rendered" for a in items)

    def test_neutral_animation_matches_unanimated_render(self, client,
                                                       dev_ffmpeg,
                                                       tmp_path):
        """All-neutral committed state decodes pixel-identical to the
        un-animated clip (IA-R04 at the render boundary)."""
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        v1 = _detail(client, pid, t["id"])["tracks"][0]["id"]
        src = _quarters(dev_ffmpeg, tmp_path / "q.mp4", dur=1.0)
        a = _cas_video(client, pid, src, "a.mp4")
        b = _cas_video(client, pid, src, "b.mp4")
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t["id"], "asset_id": a["id"]})
        cid = _detail(client, pid, t["id"])["clips"][0]["id"]
        _set_anim(client, cid, {"channels": [
            _qch("pos_x", keys=[{"frame": 0, "value": 0.0,
                                 "interp": "hold"}]),
            _qch("opacity", static=1.0)]})
        out_anim, _ = self._render(client, pid, t["id"])
        # second timeline, same bytes, no animation
        t2 = _tl(client, pid, name="plain")
        v2 = _detail(client, pid, t2["id"])["tracks"][0]["id"]
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t2["id"], "asset_id": b["id"]})
        out_plain, _ = self._render(client, pid, t2["id"])
        from PIL import ImageChops
        fa = _frame(out_anim, 10)
        fp = _frame(out_plain, 10)
        extrema = ImageChops.difference(fa, fp).getextrema()
        assert max(e[1] for e in extrema) <= 4


# ─────────────── Layer 4 — I6-Q rendered lifecycle ─────────────────
#
# Decoded-output qualification of the authoritative operations the I6-M
# merge gate found unqualified (I6-R09): split, positional move, clip
# duplication, project duplication, undo/redo, backup restore, staged
# subplan continuity, objective A/V sync and real-job cancellation.


def _img_diff(a, b) -> int:
    """Max absolute per-channel delta between two RGB PIL images."""
    from PIL import ImageChops
    return max(hi for _, hi in ImageChops.difference(a, b).getextrema())


def _probe_near(img, x, y, check, r=6) -> bool:
    """Any pixel within Chebyshev distance r of (x,y) satisfies the
    color check — sub-pixel transform boundaries land within the
    tolerance patch instead of asserting one exact pixel."""
    w, h = img.size
    cx, cy = round(x), round(y)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            xx, yy = cx + dx, cy + dy
            if 0 <= xx < w and 0 <= yy < h and check(
                    img.getpixel((xx, yy))):
                return True
    return False


def _expected_xy(px_: float, py_: float, v: dict) -> tuple:
    """Canvas landing point of fitted-frame pixel (px,py) under the
    canonical forward affine M(q) = base + pos + a + R·S·(q − a).
    On the exact-fit 160x120 canvas base = (0,0) and FW/FH = 160/120."""
    rad = math.radians(v.get("rotation_deg", 0.0))
    ax = v.get("anchor_x", 0.5) * 160
    ay = v.get("anchor_y", 0.5) * 120
    u, w_ = px_ - ax, py_ - ay
    sx, sy = v.get("scale_x", 1.0), v.get("scale_y", 1.0)
    c, s = math.cos(rad), math.sin(rad)
    return (v.get("pos_x", 0.0) + ax + c * sx * u - s * sy * w_,
            v.get("pos_y", 0.0) + ay + s * sx * u + c * sy * w_)


def _pcm_s16(ffmpeg: str, path: Path, tmp: Path) -> array:
    """The output's audio decoded to mono 48 kHz s16 samples."""
    raw = tmp / (path.stem + "-pcm.raw")
    r = subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-i", str(path), "-vn",
         "-ac", "1", "-ar", "48000", "-f", "s16le", str(raw)],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return array("h", raw.read_bytes())


def _rms(buf, lo: int, hi: int) -> float:
    seg = buf[lo:hi]
    if not seg:
        return 0.0
    return math.sqrt(sum(v * v for v in seg) / len(seg))


def _av_pulse(ffmpeg: str, path: Path) -> Path:
    """160x120@24 quadrant video (2 s) + an 880 Hz tone gated on at
    exactly t=1.25 s — the objective audio event aligned with the
    animated position jump at tl frame 30 in test_av_event_sync."""
    enc = tx.h264_encoder(ffmpeg, supervise.run)
    filt = ("color=c=0x202020:s=160x120:r=24:d=2,"
            "drawbox=x=0:y=0:w=80:h=60:c=red:t=fill,"
            "drawbox=x=80:y=0:w=80:h=60:c=green:t=fill,"
            "drawbox=x=0:y=60:w=80:h=60:c=blue:t=fill")
    r = subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", filt,
         "-f", "lavfi", "-i",
         "sine=frequency=880:duration=2,volume=0:enable='lt(t,1.25)'",
         "-c:v", enc, "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path)],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return path


@pytest.mark.usefixtures("media_tools")
class TestRenderedLifecycle:
    """I6-Q Option-B corrective qualification — lifecycle operations,
    staged subplans, A/V sync and cancellation asserted on decoded
    output. Same canvas conventions as TestRealAnimRender: source
    profile = 160x120 exact fit, quadrant centers TL(40,30) TR(120,30)
    BL(40,90) BR(120,90), 48 frames @24 fps per 2 s clip."""

    def _setup(self, client, dev_ffmpeg, tmp_path, *, dur=2.0,
               audio=False, synth=None):
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        src = (synth(dev_ffmpeg, tmp_path / "q.mp4") if synth else
               _quarters(dev_ffmpeg, tmp_path / "q.mp4", dur=dur,
                         audio=audio))
        asset = _cas_video(client, pid, src, "q.mp4")
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t["id"], "asset_id": asset["id"]})
        cid = _detail(client, pid, t["id"])["clips"][0]["id"]
        return pid, t["id"], cid

    def _render(self, client, pid, tid, profile="source"):
        """Render and return (output path, new rendered-asset id)."""
        p = _preview(client, pid, "timeline.export",
                     {"timeline_id": tid, "profile": profile})
        rt = p["resolved_timeline"]
        r = _commit(client, pid, "timeline.export",
                    {"timeline_id": tid, "profile": profile,
                     "expected_timeline": {"id": tid,
                                           "revision": rt["revision"]},
                     "expected_edl_sha": rt["edl_sha256"]})
        jid = r["job_id"]
        job = wait_for_job(client, pid, jid, timeout=300)
        assert job["status"] == "succeeded", job.get("error")
        items = client.get(f"/api/projects/{pid}/assets").json()["items"]
        # Correlate deterministically by the job-scoped output name —
        # project.duplicate can clone an earlier rendered asset into a
        # project, so "newest by id-diff" is ambiguous.
        out = next(a for a in items if a["origin"] == "rendered"
                   and a["uri"].endswith(f"{jid}-export.mp4"))
        return (Path(client.app.state.settings.data_dir) / out["uri"],
                out["id"])

    # ---- Q1: lifecycle continuity on decoded output ----

    def test_split_continuity_rendered(self, client, dev_ffmpeg,
                                       tmp_path):
        """Q1.1 + Q1.8 — an ease-in-out pos_x segment crossing the
        split point (tl 30 of 48): after the governed split the render
        decodes identically at every sampled frame — the right
        fragment's rebased origin + boundary key reproduce the curve —
        and the right fragment remains independently animatable."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "ease_in_out"},
            {"frame": 48, "value": 48.0, "interp": "ease_in_out"}])]})
        out0, _ = self._render(client, pid, tid)
        f0 = {n: _frame(out0, n) for n in (0, 15, 30, 40, 47)}

        _commit(client, pid, "timeline.clip.split",
                {"timeline_id": tid, "clip_id": cid, "at_frame": 30})
        clips = sorted(_detail(client, pid, tid)["clips"],
                       key=lambda c: c["start_frames"])
        assert len(clips) == 2
        assert clips[0]["start_frames"] == 0
        assert clips[1]["start_frames"] == 30
        assert clips[1]["id"] != cid

        out1, _ = self._render(client, pid, tid)
        # no lost/duplicated boundary frames: same total extent
        assert engine.probe(out1)["frames"] == 48
        for n, f in f0.items():
            assert _img_diff(f, _frame(out1, n)) <= 3, (
                f"frame {n}: post-split render diverged")

        # Governed edit on the right fragment only — clip-local frame
        # 10 = tl 40 (frame operand is clip-local; the stored key
        # lands at channel frame 40 through the fragment's −30 origin).
        _commit(client, pid, "timeline.anim.set",
                {"timeline_id": tid, "clip_id": clips[1]["id"],
                 "param": "pos_x", "frame": 10, "value": 90.0,
                 "interp": "hold"})
        out2, _ = self._render(client, pid, tid)
        # Left-half frames keep their ease values — semantic probes,
        # not raw diffs: x264 rc-lookahead (~40f) reallocates bits in
        # earlier frames when later content changes, so cross-edit
        # renders of identical content differ by up to ~15 LSB.
        f0p = _frame(out2, 0)
        assert _is_red(_px(f0p, 10, 30))          # pos 0: TL-red at rest
        f15 = _frame(out2, 15)
        assert _is_red(_px(f15, 25, 30))          # pos≈11: red band
        assert _is_dark(_px(f15, 4, 30))          # pos≈11: vacated edge
        # Right fragment visibly re-animated: the new key reshapes the
        # ease segment ending at stored 40 → tl 32 evaluates ≈80.6
        # (was 35.6) — TL-red's left edge moved well past x=75.
        f32 = _frame(out2, 32)
        assert _is_dark(_px(f32, 75, 30))
        assert _is_red(_px(f32, 100, 30))
        # tl ≥40 — the hold key engages: pos pinned at 90.
        for n in (40, 47):
            f = _frame(out2, n)
            assert _is_red(_px(f, 95, 30))        # TL-red shifted +90
            assert _is_dark(_px(f, 85, 30))       # vacated left edge

    def test_positional_move_continuity_rendered(self, client,
                                                 dev_ffmpeg,
                                                 tmp_path):
        """Q1.2 — nonzero positional move: the moved render equals the
        original render shifted by the move delta (animation phase
        follows the clip, no restart), with a bare-canvas gap."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch(
            "pos_x", domain="source_content", keys=[
                {"frame": 0, "value": 0.0, "interp": "linear"},
                {"frame": 48, "value": 48.0, "interp": "linear"}])]})
        self._render(client, pid, tid)
        _commit(client, pid, "timeline.clip.move",
                {"timeline_id": tid, "clip_id": cid,
                 "start_frames": 24})
        out1, _ = self._render(client, pid, tid)
        assert engine.probe(out1)["frames"] == 72
        assert _is_dark(_px(_frame(out1, 12), 40, 30))  # gap is bare
        # Clip content frame n renders at tl frame n+24 with pos=n
        # (linear 0→48): semantic probes verify identical animation
        # phase at the shifted position — robust to rc-lookahead
        # reallocations across the changed stream length.
        for n in (0, 15, 30, 47):
            f = _frame(out1, n + 24)
            assert _is_red(_px(f, n + 40, 30)), (
                f"frame {n}: red band not at pos {n}")
            if n + 120 <= 158:
                assert _is_green(_px(f, n + 120, 30))

    def test_clip_duplicate_rendered_independent(self, client,
                                                 dev_ffmpeg, tmp_path):
        """Q1.3 — governed clip duplication renders an identical
        animated copy at +48 frames with new channel identities; a
        governed edit on the duplicate changes only its frames."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 48, "value": 48.0, "interp": "linear"}])]})
        _commit(client, pid, "timeline.clip.duplicate",
                {"timeline_id": tid, "clip_id": cid})
        clips = sorted(_detail(client, pid, tid)["clips"],
                       key=lambda c: c["start_frames"])
        assert len(clips) == 2
        orig, dup = clips
        assert dup["id"] != cid and dup["start_frames"] == 48
        oc = {c["param"]: c["id"] for c in
              (orig.get("animation") or {}).get("channels") or []}
        dc = {c["param"]: c["id"] for c in
              (dup.get("animation") or {}).get("channels") or []}
        assert oc["pos_x"] != dc["pos_x"]  # independent identities

        out0, _ = self._render(client, pid, tid)
        # Copy decodes the same animated values at +48 frames — pos=n
        # at tl frame 48+n. Semantic probes: two clip instances run
        # through separate graph inputs/encode blocks, so raw pixel
        # diffs see codec-edge noise (a ±55-LSB band at the blue
        # quadrant's 2-px edges) while animation values must match.
        for n in (0, 15, 30, 47):
            f = _frame(out0, n + 48)
            assert _is_red(_px(f, n + 40, 30)), (
                f"dup frame {48 + n}: red band not at pos {n}")
            if n + 120 <= 158:
                assert _is_green(_px(f, n + 120, 30))

        _commit(client, pid, "timeline.anim.set",
                {"timeline_id": tid, "clip_id": dup["id"],
                 "param": "pos_x", "frame": 0, "value": 80.0,
                 "interp": "hold", "replace": True})
        out1, _ = self._render(client, pid, tid)
        # Original half untouched — semantic probes (pos=n at frame n);
        # raw diffs would see rc-lookahead reallocations from the
        # changed dup content in the same stream.
        for n in (0, 15, 30, 47):
            f = _frame(out1, n)
            assert _is_red(_px(f, n + 40, 30))
            if n + 120 <= 158:
                assert _is_green(_px(f, n + 120, 30))
        f70 = _frame(out1, 70)  # dup frame 22: pos held at 80
        assert _is_red(_px(f70, 90, 30))   # TL-red shifted +80
        assert _is_dark(_px(f70, 75, 30))  # vacated left edge

    def test_project_duplicate_rendered_independent(self, client,
                                                    dev_ffmpeg,
                                                    tmp_path):
        """Q1.4 — project.duplicate renders identical animated output;
        an edit inside the copy leaves the source project untouched."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 48, "value": 48.0, "interp": "linear"}])]})
        out0, _ = self._render(client, pid, tid)

        r = _commit(client, pid, "project.duplicate", {"name": "Dup"})
        pid2 = r["duplicate_project_id"]
        t2 = client.get(f"/api/projects/{pid2}/timelines").json()[0]
        d2 = _detail(client, pid2, t2["id"])
        assert t2["id"] != tid and d2["clips"][0]["id"] != cid
        out1, _ = self._render(client, pid2, t2["id"])
        for n in (0, 15, 30, 47):
            assert _img_diff(_frame(out0, n), _frame(out1, n)) <= 3

        cid2 = d2["clips"][0]["id"]
        _commit(client, pid2, "timeline.anim.set",
                {"timeline_id": t2["id"], "clip_id": cid2,
                 "param": "pos_x", "frame": 0, "value": 80.0,
                 "interp": "hold", "replace": True})
        out2, _ = self._render(client, pid2, t2["id"])
        assert _is_red(_px(_frame(out2, 0), 90, 30))  # copy: +80 shift
        f0o = _frame(out0, 0)  # original render unchanged
        assert _is_red(_px(f0o, 10, 30))
        assert not _is_red(_px(f0o, 90, 30))
        chans = (_detail(client, pid, tid)["clips"][0]
                 .get("animation") or {}).get("channels") or []
        pos = next(c for c in chans if c["param"] == "pos_x")
        assert pos["keys"][0]["value"] == 0.0

    def test_undo_redo_rendered(self, client, dev_ffmpeg, tmp_path):
        """Q1.5 + Q1.6 — timeline undo/redo restore the rendered
        animation exactly: baseline → governed anim.set → undo → redo
        all produce the corresponding decoded output."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 48, "value": 48.0, "interp": "linear"}])]})
        # Snapshot-embedding commit: anim rows are set through the
        # service path AFTER the insert revision — one governed command
        # (the same construction the I2 undo test uses) embeds them in
        # the newest revision snapshot that undo restores.
        _commit(client, pid, "timeline.clip.move",
                {"timeline_id": tid, "clip_id": cid, "start_frames": 0})
        out_base, _ = self._render(client, pid, tid)

        _commit(client, pid, "timeline.anim.set",
                {"timeline_id": tid, "clip_id": cid, "param": "pos_x",
                 "frame": 0, "value": 80.0, "interp": "hold",
                 "replace": True})
        out_edit, _ = self._render(client, pid, tid)
        assert _is_red(_px(_frame(out_edit, 10), 90, 30))

        _commit(client, pid, "timeline.undo", {"timeline_id": tid})
        out_undo, _ = self._render(client, pid, tid)
        for n in (0, 15, 30, 47):
            assert _img_diff(_frame(out_base, n),
                             _frame(out_undo, n)) <= 3

        _commit(client, pid, "timeline.redo", {"timeline_id": tid})
        out_redo, _ = self._render(client, pid, tid)
        for n in (0, 15, 30, 47):
            assert _img_diff(_frame(out_edit, n),
                             _frame(out_redo, n)) <= 3

    def test_backup_restore_rendered(self, client, dev_ffmpeg,
                                     tmp_path):
        """Q1.7 — backup export + package import restore the committed
        animation (format v8 manifest carries anim_channels); the
        restored project's timeline renders the same frames under a
        remapped clip identity."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("pos_x", keys=[
                {"frame": 0, "value": 0.0, "interp": "linear"},
                {"frame": 48, "value": 48.0, "interp": "linear"}]),
            _qch("opacity", static=1.0)]})
        out0, _ = self._render(client, pid, tid)

        r = _commit(client, pid, "backup.export", {"kind": "backup"})
        job = wait_for_job(client, pid, r["job_id"], timeout=120)
        assert job["status"] == "succeeded", job.get("error")
        pkg = Path(job["result_json"]["package_path"])
        with zipfile.ZipFile(pkg) as zf:
            manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format_version"] == 15
        assert {row["param"] for row in
                manifest["entities"]["anim_channels"]} == {
                    "pos_x", "opacity"}

        imp = client.post("/api/packages/import",
                          json={"package_path": str(pkg)})
        assert imp.status_code == 200, imp.text
        pid2 = imp.json()["project_id"]
        job = wait_for_job(client, pid2, imp.json()["job_id"],
                           timeout=120)
        assert job["status"] == "succeeded", job.get("error")
        t2 = client.get(f"/api/projects/{pid2}/timelines").json()[0]
        dc = _detail(client, pid2, t2["id"])["clips"][0]
        assert dc["id"] != cid  # remapped identity
        chans = (dc.get("animation") or {}).get("channels") or []
        assert {c["param"] for c in chans} == {"pos_x", "opacity"}
        out1, _ = self._render(client, pid2, t2["id"])
        for n in (0, 15, 30, 47):
            assert _img_diff(_frame(out0, n), _frame(out1, n)) <= 3

    # ---- Q2: simultaneous channels + staged continuity ----

    def test_simultaneous_channels_rendered(self, client, dev_ffmpeg,
                                            tmp_path):
        """Q2.1 — pos_x, scale, rotation and opacity animating
        simultaneously about a corner anchor: decoded markers agree
        with the single composed canonical affine at the initial
        frame, the interior keyframe boundary and the final frame."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("pos_x", keys=[
                {"frame": 0, "value": 0.0, "interp": "linear"},
                {"frame": 24, "value": 20.0, "interp": "linear"},
                {"frame": 48, "value": 40.0, "interp": "linear"}]),
            _qch("scale_x", keys=[
                {"frame": 0, "value": 1.0, "interp": "linear"},
                {"frame": 48, "value": 0.5, "interp": "linear"}]),
            _qch("scale_y", keys=[
                {"frame": 0, "value": 1.0, "interp": "linear"},
                {"frame": 48, "value": 0.5, "interp": "linear"}]),
            _qch("rotation_deg", keys=[
                {"frame": 0, "value": 0.0, "interp": "linear"},
                {"frame": 48, "value": 90.0, "interp": "linear"}]),
            _qch("anchor_x", static=0.0), _qch("anchor_y", static=0.0),
            _qch("opacity", keys=[
                {"frame": 0, "value": 1.0, "interp": "linear"},
                {"frame": 48, "value": 0.4, "interp": "linear"}])]})
        out, _ = self._render(client, pid, tid)

        f0 = _frame(out, 0)  # unmodified layout
        assert _is_red(_px(f0, 40, 30)) and _is_green(_px(f0, 120, 30))

        # Interior keyframe boundary at cf 24: pos 20, scale .75,
        # rot 45°, opacity .7 — the TL-red source point (40,30) must
        # land at the composed-affine prediction.
        ex, ey = _expected_xy(40, 30, {
            "pos_x": 20.0, "scale_x": 0.75, "scale_y": 0.75,
            "rotation_deg": 45.0, "anchor_x": 0.0, "anchor_y": 0.0})
        f24 = _frame(out, 24)
        assert _probe_near(f24, ex, ey,
                           lambda p: p[0] > p[1] + 20
                           and p[0] > p[2] + 20), (
            f"red marker expected near ({ex:.0f},{ey:.0f}); "
            "composed transform diverged")

        # Final frame: pos≈39.2, scale≈0.51, rot≈88°, opacity≈0.41.
        ex2, ey2 = _expected_xy(40, 30, {
            "pos_x": 20.0 + (40.0 - 20.0) * 23 / 24,
            "scale_x": 1.0 - 0.5 * 47 / 48,
            "scale_y": 1.0 - 0.5 * 47 / 48,
            "rotation_deg": 90.0 * 47 / 48,
            "anchor_x": 0.0, "anchor_y": 0.0})
        f47 = _frame(out, 47)
        assert _probe_near(f47, ex2, ey2,
                           lambda p: p[0] > p[1] + 15
                           and p[0] > p[2] + 15), (
            f"dimmed red marker expected near ({ex2:.0f},{ey2:.0f})")

    def test_staged_render_matches_uninterrupted(self, client,
                                                 dev_ffmpeg, tmp_path,
                                                 monkeypatch):
        """Q2.2 — ADE_STAGE_MAX_INPUTS=2 with three ever-active sources
        forces a real ffv1/pcm intermediate stage boundary at tl 36
        through the ease-in-out pos_x segment; the staged render
        decodes identically to the uninterrupted render — the
        anim_cf0 rebase keeps the phase."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "ease_in_out"},
            {"frame": 48, "value": 48.0, "interp": "ease_in_out"}])]})
        # Two further UNIQUE sources on overlay lanes, non-overlapping
        # — max simultaneous 2 (capacity OK) but ever-active 3 → the
        # window must split inside the animated clip at tl 36.
        # 160x30 strips letterbox to the canvas's middle band so row 20
        # still exposes the animated base at every frame.
        ov = _track(client, pid, tid, kind="overlay", name="ov")
        b = _quarters(dev_ffmpeg, tmp_path / "b.mp4", dur=0.5,
                      size="160x30")
        _commit(client, pid, "timeline.clip.place",
                {"timeline_id": tid, "track_id": ov["id"],
                 "asset_id": _cas_video(client, pid, b, "b.mp4")["id"],
                 "start_frames": 24})
        ov2 = _track(client, pid, tid, kind="overlay", name="ov2")
        c = _quarters(dev_ffmpeg, tmp_path / "c.mp4", dur=0.5,
                      size="160x30")
        _commit(client, pid, "timeline.clip.place",
                {"timeline_id": tid, "track_id": ov2["id"],
                 "asset_id": _cas_video(client, pid, c, "c.mp4")["id"],
                 "start_frames": 36})

        out0, _ = self._render(client, pid, tid)
        monkeypatch.setenv("ADE_STAGE_MAX_INPUTS", "2")
        out1, _ = self._render(client, pid, tid)
        assert engine.probe(out1)["frames"] == 48
        # Measured animation phase: TL-red's left edge = rendered pos_x
        # (row 20 stays above both overlays). Boundary region
        # 33–40 brackets the tl-36 split: a rebasing bug would restart
        # the phase at ~0 there; identical edges prove continuity.
        # Two separate graph invocations decode identical content with
        # ≤2-px edge-band codec noise — the edge position is the
        # qualified observable, not LSB equality.
        def edge(path, n):
            f = _frame(path, n)
            for x in range(160):
                if _is_red(f.getpixel((x, 20))):
                    return x
            return None
        for n in (0, 10, 15, 20, 23, 24, 25, 30, 33, 35, 36, 37, 40, 47):
            e0, e1 = edge(out0, n), edge(out1, n)
            assert e0 is not None and e1 is not None
            assert abs(e0 - e1) <= 2, (
                f"frame {n}: rendered pos diverges "
                f"({e0} vs {e1}) across the stage boundary")
        # continuity across the boundary: ease(36/48) ≈ 40.5 — a
        # restart would put the staged edge back at ~0.
        assert 38 <= edge(out1, 36) <= 43

    # ---- Q3: objective A/V sync + N3 automation in transform ----

    def test_av_event_sync(self, client, dev_ffmpeg, tmp_path):
        """Q3.1 — objective event alignment: a hold-jump pos_x (+60 at
        tl 30 = 1.25 s) against an 880 Hz pulse starting at source
        t=1.25 s. Both onsets are MEASURED on the decoded output."""
        pid, tid, cid = self._setup(
            client, dev_ffmpeg, tmp_path, synth=_av_pulse)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "hold"},
            {"frame": 30, "value": 60.0, "interp": "hold"}])]})
        out, _ = self._render(client, pid, tid)

        # Video event: +60 shift first paints red over the green half
        # at tl frame 30.
        fv = next(n for n in range(48)
                  if _is_red(_px(_frame(out, n), 100, 30)))
        assert fv == 30
        # Audio event: first window whose RMS crosses the floor.
        pcm = _pcm_s16(dev_ffmpeg, out, tmp_path)
        ta = next(i / 48000
                  for i in range(0, len(pcm) - 240, 240)
                  if _rms(pcm, i, i + 240) > 2000)
        offset = ta - fv / 24.0
        # Expected 0. Justified bound: AAC encoder priming ≈ 1024–2048
        # samples (~21–43 ms @48 kHz) + one tl frame (41.7 ms) + onset
        # window quantization (~10 ms) → |offset| ≤ 0.10 s.
        assert abs(offset) <= 0.10, (
            f"A/V event offset {offset * 1000:.0f} ms exceeds the "
            "justified 100 ms bound")

    def test_n3_automation_gain_rendered(self, client, dev_ffmpeg,
                                         tmp_path):
        """Q3.2 + Q3.3 — a step −18 dB lane automation at tl 24 folds
        into the transformed clip's embedded audio: measured output
        RMS drops to 10^(−18/20) ≈ 0.126 of the pre-gain level."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path,
                                    audio=True)
        _set_anim(client, cid, {"channels": [
            _qch("pos_x", static=30.0)]})
        v1 = _detail(client, pid, tid)["tracks"][0]["id"]
        _commit(client, pid, "timeline.track.automation",
                {"timeline_id": tid, "track_id": v1,
                 "points": [{"at_tl_frames": 0, "gain_db": 0},
                            {"at_tl_frames": 24, "gain_db": -18}],
                 "interp": "step"})
        out, _ = self._render(client, pid, tid)
        pcm = _pcm_s16(dev_ffmpeg, out, tmp_path)
        early = _rms(pcm, int(0.20 * 48000), int(0.90 * 48000))
        late = _rms(pcm, int(1.30 * 48000), int(1.90 * 48000))
        assert early > 1000  # audible base level (440 Hz sine through
        # the limiter chain: measured ≈2.0 k RMS ≈ −21 dBFS)
        ratio = late / early
        # Expected 0.126; bound ±3 dB ≈ [0.09, 0.18] for AAC frame
        # quantization + resampler ringing at the step boundary
        # (windows sit ≥0.1 s inside each constant-gain region).
        assert 0.09 <= ratio <= 0.18, (
            f"automation gain ratio {ratio:.3f} outside "
            "[0.09, 0.18] (−18 dB ± 3 dB)")

    # ---- Q4: deterministic animated-export cancellation ----

    def test_animated_export_cancel_cleanup(self, client, dev_ffmpeg,
                                            tmp_path):
        """Q4 — a heavy animated export (720p profile → a real geq
        render taking seconds) is cancelled while RUNNING via the
        governed jobs API; the terminal state is 'cancelled', no
        rendered asset is created, and the job work dir is clean."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 48, "value": 40.0, "interp": "linear"}])]})
        p = _preview(client, pid, "timeline.export",
                     {"timeline_id": tid, "profile": "720p"})
        rt = p["resolved_timeline"]
        r = _commit(client, pid, "timeline.export",
                    {"timeline_id": tid, "profile": "720p",
                     "expected_timeline": {"id": tid,
                                           "revision": rt["revision"]},
                     "expected_edl_sha": rt["edl_sha256"]})
        jid = r["job_id"]
        # Deterministic admission gate: poll the durable job row until
        # it leaves 'queued' — the geq 720p render holds 'running' for
        # ≫ the poll period; a terminal state before 'running' would
        # mean the job never started.
        status = "queued"
        for _ in range(600):
            job = next(j for j in client.get(
                f"/api/projects/{pid}/jobs").json() if j["id"] == jid)
            status = job["status"]
            if status != "queued":
                break
            time.sleep(0.1)
        assert status == "running", (
            f"job not admitted to running state (status={status})")
        resp = client.post(f"/api/jobs/{jid}/cancel")
        assert resp.status_code == 200, resp.text
        job = wait_for_job(client, pid, jid, timeout=120)
        assert job["status"] == "cancelled"
        items = client.get(f"/api/projects/{pid}/assets").json()["items"]
        assert not any(a["origin"] == "rendered" for a in items)
        work = (Path(client.app.state.settings.data_dir)
                / "jobs" / pid)
        leftovers = ([f.name for f in work.glob(f"{jid}-*")]
                     if work.is_dir() else [])
        assert not leftovers, f"uncleaned export artifacts: {leftovers}"
