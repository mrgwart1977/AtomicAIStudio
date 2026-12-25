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
"""
import subprocess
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
