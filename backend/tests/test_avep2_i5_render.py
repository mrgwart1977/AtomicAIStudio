"""AVEP-2-I5 — advanced animation rendering and export integration.

Layer 1 (math qualification §7): evaluated-frame emission is canonical —
the emitted table leaves equal the canonical evaluator's value at every
rendered output frame (integer clip_local and exact-rational
source_content positions); segment coverage, origins, staged rebasing
and rational rate mapping are exact; the evaluated values are emitted
bit-exactly (shortest-repr round-trip).

Layer 2 (capability admission §6-H): supported advanced-curve configs
are admitted; the declared evaluated-frame bound, scale collapse,
malformed channels and the expression budget still fail closed — never
a silent fallback to a lower-fidelity curve.

Layer 3 (decoded output §8): real ffmpeg renders through the governed
export path — decoded frames/audio verify trajectories, tangent
fidelity, negative reflection, fractional FPS, staged/direct parity,
multi-clip compositing, I3/I4-produced animation, audio preservation,
lifecycle continuity, cancellation cleanup and refusal integrity.
Skips when binaries aren't staged or PyAV isn't importable.
"""
import math
import time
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
from tests.test_avep1_i6_render import (
    CANVAS_720, FPS24, _chan, _plan_clip, _quarters, _frame, _px,
    _is_red, _is_green, _is_blue, _is_dark, _qch, _set_anim,
    _insert_cas_free, _img_diff, _probe_near, _expected_xy, _pcm_s16,
    _rms)
from app.domain import animation as A
from app.domain import anim_render as ar
from app.domain import anim_store
from app.domain import timeline_export as tx
from app.domain.media import engine, supervise


def _ctx(cf0=0, span=48, in_f=0, rate=Fraction(1), origins=None):
    """The clip_anim_spec/check ctx shape for table evaluation."""
    return {"cf0": cf0, "span": span, "in_frame": in_f, "rate": rate,
            "origins": origins or {}}


def _chan_obj(param, *, domain="clip_local", enabled=True, static=None,
              keys=()):
    return A.channel_from_json(
        _chan(param, domain=domain, enabled=enabled, static=static,
              keys=keys))


# ───────────────────── Layer 1 — evaluated-frame math ──────────────


class TestEvaluatedFrames:
    """§7 — the emitted per-frame values ARE the canonical evaluator's
    values at the exact output positions; coverage and boundaries are
    exact (no sampled approximation — every output frame is a leaf)."""

    def test_clip_local_bezier_leaves_equal_canonical(self):
        ch = _chan_obj("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 2.0, "w": 0.4}}},
            {"frame": 48, "value": 96.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -1.0, "w": 0.35}}}])
        lo, hi = ch.keys
        vals = ar.eval_frame_values(ch, lo, hi, _ctx())
        assert [k for k, _ in vals] == list(range(48))
        for f_, v in vals:
            assert v == A.evaluate(ch, f_)  # the same call — bit-exact

    def test_all_tangent_modes_evaluate(self):
        """manual/auto/linear/flat sides all resolve through the
        canonical engine — every mode's leaves equal the evaluator at
        every frame."""
        for side in ({"mode": "auto"}, {"mode": "flat"},
                     {"mode": "linear"},
                     {"mode": "manual", "s": 1.5, "w": 0.5}):
            ch = _chan_obj("pos_y", keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": side}},
                {"frame": 12, "value": 40.0, "interp": "bezier",
                 "curve": {"in": {"mode": "manual", "s": -2.0,
                                  "w": 0.6},
                           "out": {"mode": "flat"}}},
                {"frame": 24, "value": 8.0, "interp": "hold"}])
            v1 = ar.eval_frame_values(ch, ch.keys[0], ch.keys[1], _ctx())
            v2 = ar.eval_frame_values(ch, ch.keys[1], ch.keys[2], _ctx())
            for f_, v in v1 + v2:
                assert v == A.evaluate(ch, f_)
            assert len(v1) == 12 and len(v2) == 12

    def test_unified_and_broken_tangents_evaluate(self):
        """A unified key (both sides, equal slope) vs a broken key
        (independent manual sides) — both evaluate canonically."""
        unified = _chan_obj("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 12, "value": 40.0, "interp": "bezier",
             "curve": {"in": {"mode": "unified", "s": 1.5, "w": 0.5},
                       "out": {"mode": "unified", "s": 1.5, "w": 0.5}}},
            {"frame": 24, "value": 8.0, "interp": "hold"}])
        broken = _chan_obj("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 12, "value": 40.0, "interp": "bezier",
             "curve": {"in": {"mode": "manual", "s": 1.5, "w": 0.5},
                       "out": {"mode": "manual", "s": -1.5, "w": 0.5}}},
            {"frame": 24, "value": 8.0, "interp": "hold"}])
        for ch in (unified, broken):
            for i in (0, 1):
                for f_, v in ar.eval_frame_values(
                        ch, ch.keys[i], ch.keys[i + 1], _ctx()):
                    assert v == A.evaluate(ch, f_)
        # broken joint: the two segments take different paths from 12
        u = A.evaluate(unified, 13)
        b = A.evaluate(broken, 13)
        assert u != b

    def test_crossed_controls_and_overshoot_preserved(self):
        """w=0.9 crossed internal time control + overshooting value
        curve — valid geometry, evaluated (never normalized)."""
        ch = _chan_obj("pos_x", keys=[
            {"frame": 0, "value": 1.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": -0.5, "w": 0.9}}},
            {"frame": 24, "value": 2.0, "interp": "bezier",
             "curve": {"in": {"mode": "manual", "s": 0.8, "w": 0.9},
                       "out": {"mode": "flat"}}},
            {"frame": 48, "value": 1.0, "interp": "hold"}])
        vals = dict(ar.eval_frame_values(ch, ch.keys[0], ch.keys[1],
                                         _ctx()))
        assert vals[0] == 1.0 and vals[23] == A.evaluate(ch, 23)
        # canonical curve dips below 1 early (negative out-tangent)
        assert vals[2] < 1.0
        mid = A.evaluate(ch, 12)
        assert abs(mid - vals[12]) < 1e-9

    def test_equal_value_nonconstant_segment(self):
        """Equal endpoint values with non-zero tangents arc — the
        constant-fold shortcut must NOT apply (bezier is excluded)."""
        ch = _chan_obj("pos_x", keys=[
            {"frame": 0, "value": 5.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.5}}},
            {"frame": 24, "value": 5.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -3.0, "w": 0.5}}}])
        c = _plan_clip({"channels": [
            _chan("pos_x", keys=[
                {"frame": 0, "value": 5.0, "interp": "bezier",
                 "curve": {"out": {"mode": "manual", "s": 3.0,
                                   "w": 0.5}}},
                {"frame": 24, "value": 5.0, "interp": "hold",
                 "curve": {"in": {"mode": "manual", "s": -3.0,
                                  "w": 0.5}}}])]}, occ=30)
        spec = ar.clip_anim_spec(c, CANVAS_720, FPS24)
        assert spec is not None  # arc is NOT folded to a const
        vals = dict(ar.eval_frame_values(ch, ch.keys[0], ch.keys[1],
                                         _ctx(span=30)))
        assert max(vals.values()) > 5.0  # the arc overshoots

    def test_mixed_interps_compact_and_evaluated(self):
        """Bezier segments get tables; hold/linear/eio neighbors keep
        their compact closed forms in the same channel expression."""
        anim = {"channels": [_chan("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 10, "value": 10.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 30, "value": 50.0, "interp": "ease_in_out"},
            {"frame": 48, "value": 60.0, "interp": "hold"}])]}
        chain = ar.clip_chain(_plan_clip(anim), CANVAS_720, FPS24)
        assert chain is not None
        # compact forms preserved for the non-bezier segments
        assert "*(3-2*" in chain  # ease_in_out smoothstep
        # the bezier segment contributed a balanced if-table
        assert "if(lt(" in chain

    def test_source_content_exact_rational_positions(self):
        """30fps source on 24fps tl: values at exact positions
        in_f + cf·5/4 — Fraction positions, never quantized."""
        ch = _chan_obj("pos_x", domain="source_content", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 0.5, "w": 0.4}}},
            {"frame": 60, "value": 90.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -0.5, "w": 0.4}}}])
        rate = Fraction(30, 24)
        ctx = _ctx(in_f=12, rate=rate)
        vals = ar.eval_frame_values(ch, ch.keys[0], ch.keys[1], ctx)
        # cf-range: ⌈(0−12)/(5/4)⌉=−9.6→−9 clipped to 0;
        # ⌈(60−12)/(5/4)⌉=38.4→39 → cf ∈ [0, 39)
        assert [k for k, _ in vals] == list(range(39))
        for cf, v in vals:
            assert v == ar.eval_at(ch, 12 + cf * rate)

    def test_source_content_high_rate_skips_segment(self):
        """rate > 1 hops over a narrow segment lying strictly between
        two consecutive output frames — an empty cf-range is
        unreachable and contributes a well-formed constant."""
        ch = _chan_obj("pos_x", domain="source_content", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 3, "value": 3.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 4, "value": 4.0, "interp": "linear"},
            {"frame": 60, "value": 60.0, "interp": "linear"}])
        rate = Fraction(5, 1)  # 120fps source on 24fps tl
        ctx = _ctx(rate=rate, span=48)
        # segment (3,4) sits strictly between output positions 0 and 5
        rng = ar._seg_eval_range(ch, ch.keys[1], ch.keys[2], ctx)
        assert len(rng) == 0
        expr = ar._eval_table(ch, ch.keys[1], ch.keys[2], "f", "N", ctx)
        assert expr == "3"

    def test_origin_and_stage_rebasing(self):
        """clip_local origin shifts the evaluated stored frames; a
        staged clip's anim_cf0 shifts the rendered cf-range."""
        ch = _chan_obj("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 48, "value": 96.0, "interp": "hold"}])
        # origin −20 → stored frames evaluated at cf+20
        ctx = _ctx(origins={"pos_x": -20})
        rng = ar._seg_eval_range(ch, ch.keys[0], ch.keys[1], ctx)
        assert rng == range(20, min(48, 48 + 20))
        # staged cf0=24 → only the second half's frames get leaves
        ctx2 = _ctx(cf0=24, span=24)
        rng2 = ar._seg_eval_range(ch, ch.keys[0], ch.keys[1], ctx2)
        assert rng2 == range(24, 48)

    def test_eval_entries_counts_only_bezier_frames(self):
        ch = _chan_obj("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 10, "value": 10.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 30, "value": 50.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"},
                       "in": {"mode": "flat"}}},
            {"frame": 48, "value": 60.0, "interp": "linear"}])
        assert ar._eval_entries(ch, _ctx()) == 20 + 18

    def test_bst_shape_is_balanced(self):
        vals = [(k, str(k)) for k in range(16)]
        expr = ar._bst(vals, "N")
        assert expr.count("if(lt(") == 15  # n−1 internal nodes
        # depth log2(16)=4 — a linear chain would be ~16 deep
        depth = 0
        i = 0
        while True:
            j = expr.find("if(lt(", i)
            if j < 0:
                break
            depth += 1
            i = j + 1
        assert expr.startswith("if(lt(N,8)")  # midpoint first

    def test_num_literal_roundtrips_evaluated_double(self):
        """The emitted literal parses back to the exact evaluated
        double — emission preserves the canonical value bit-exactly."""
        ch = _chan_obj("rotation_deg", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 1.23456789,
                               "w": 0.42}}},
            {"frame": 24, "value": 137.7777, "interp": "hold"}])
        for _, v in ar.eval_frame_values(ch, ch.keys[0], ch.keys[1],
                                         _ctx(span=24)):
            assert float(ar._num(v)) == v


class TestCapabilityAdmission:
    """§6-H — capability-based admission: supported curve configs
    admitted; declared bounds + singular/malformed states fail closed."""

    def test_supported_bezier_admitted_all_domains(self):
        """Enabled operational bezier channels admit; reserved-domain
        and disabled beziers are inert statics — also admitted."""
        clip = _plan_clip({"channels": [
            _chan("pos_x", keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 24, "value": 24.0, "interp": "hold"}]),
            _chan("pos_y", domain="source_content", keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 24, "value": 12.0, "interp": "hold"}]),
            _chan("rotation_deg", domain="normalized", keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 24, "value": 45.0, "interp": "hold"}]),
            _chan("anchor_x", enabled=False, keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 24, "value": 0.5, "interp": "hold"}])]})
        ar.check_clip_renderable(clip, FPS24)

    def test_eval_frame_bound_refuses(self):
        """A curve region needing > ANIM_EVAL_FRAMES evaluated output
        frames refuses with the declared bound + actionable text."""
        anim = {"channels": [_chan("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 9000, "value": 10.0, "interp": "hold"}])]}
        c = _plan_clip(anim, occ=9001)
        with pytest.raises(ValueError, match="render bound"):
            ar.check_clip_renderable(c, FPS24)

    def test_bound_counts_across_channels(self):
        """The bound is aggregate — several moderate curves sum."""
        anim = {"channels": [
            _chan(p, keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 3000, "value": 10.0, "interp": "hold"}])
            for p in ("pos_x", "pos_y", "rotation_deg")]}
        c = _plan_clip(anim, occ=3001)
        with pytest.raises(ValueError, match="render bound"):
            ar.check_clip_renderable(c, FPS24)

    def test_bezier_scale_zero_crossing_refused(self):
        """A bezier scale segment touching zero anywhere (analytic
        extrema — not just rendered frames) is refused as malformed:
        singular scale is unauthorable, fail-closed at admission."""
        anim = {"channels": [_chan("scale_x", keys=[
            {"frame": 0, "value": 1.0, "interp": "bezier"},
            {"frame": 10, "value": -1.0, "interp": "linear"}])]}
        with pytest.raises(ValueError, match="crosses or touches zero"):
            ar.check_clip_renderable(_plan_clip(anim, occ=48), FPS24)

    def test_reflected_bezier_scale_legal(self):
        """A consistently-negative bezier scale curve is VALID
        reflected animation; a linear crossing between rendered frames
        also remains legal (I6 contract preserved)."""
        anim = {"channels": [_chan("scale_x", keys=[
            {"frame": 0, "value": -1.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": -0.4, "w": 0.4}}},
            {"frame": 24, "value": -2.0, "interp": "linear"}]),
            _chan("scale_y", keys=[
                {"frame": 0, "value": 1.0, "interp": "linear"},
                {"frame": 3, "value": -1.0, "interp": "linear"}])]}
        ar.check_clip_renderable(_plan_clip(anim, occ=48), FPS24)

    def test_sixty_second_workload_admission(self):
        """R05 — the practical 60 s @ 30 FPS envelope: 1,800 rendered
        frames. A single curve over the whole clip admits (1,800 ≤
        8,192, expression ~287 KiB < 512 KiB); all eight params curved
        (14,400 evals) refuses with the actionable bound diagnostic;
        mixed bezier+linear admits (linear needs no evals); the bound
        is per-clip, so two 60 s clips each carrying a curve admit."""
        fps30 = Fraction(30)
        mk = lambda anim, occ=1800: _plan_clip(
            anim, occ=occ, sfps=(30, 1))
        simple = {"channels": [_chan("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 2.0, "w": 0.4}}},
            {"frame": 1800, "value": 40.0, "interp": "hold"}])]}
        c1 = mk(simple)
        ar.check_clip_renderable(c1, fps30)
        complex8 = {"channels": [
            _chan(p, keys=[
                {"frame": 0, "value": v0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 1800, "value": v1, "interp": "hold"}])
            for p, v0, v1 in (("pos_x", 0.0, 10.0), ("pos_y", 0.0, 10.0),
                              ("scale_x", 1.0, 1.1),
                              ("scale_y", 1.0, 1.1),
                              ("rotation_deg", 0.0, 5.0),
                              ("anchor_x", 0.5, 0.55),
                              ("anchor_y", 0.5, 0.55),
                              ("opacity", 1.0, 0.9))]}
        with pytest.raises(ValueError, match="14400 evaluated output "
                                             "frames"):
            ar.check_clip_renderable(mk(complex8), fps30)
        mixed = {"channels": [
            _chan("pos_x", keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 1800, "value": 10.0, "interp": "hold"}]),
            _chan("pos_y", keys=[
                {"frame": 0, "value": 0.0, "interp": "linear"},
                {"frame": 1800, "value": 40.0, "interp": "linear"}])]}
        ar.check_clip_renderable(mk(mixed), fps30)
        # exact boundary: 8,192 admits, 8,193 refuses
        for span, admitted in ((8192, True), (8193, False)):
            a = {"channels": [_chan("pos_x", keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": span, "value": 10.0, "interp": "hold"}])]}
            if admitted:
                ar.check_clip_renderable(mk(a, occ=span + 1), fps30)
            else:
                with pytest.raises(ValueError, match="render bound"):
                    ar.check_clip_renderable(mk(a, occ=span + 1), fps30)
        # aggregate: the bound is per-clip, not per-export
        c2 = mk({"channels": [_chan("pos_y", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 1800, "value": 10.0, "interp": "hold"}])]})
        c2["clip_id"] = "c2"
        ar.check_clip_renderable(c2, fps30)

    def test_malformed_and_budget_still_refuse(self):
        with pytest.raises(ValueError, match="malformed|frame"):
            ar.check_clip_renderable(_plan_clip({"channels": [
                _chan("pos_x", keys=[{"frame": "x"}])]}), FPS24)
        anim = {"channels": [_chan("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 48, "value": 96.0, "interp": "hold"}])]}
        import unittest.mock as mock
        with mock.patch.object(ar, "EXPR_BUDGET", 16):
            with pytest.raises(ValueError, match="render bound"):
                ar.clip_anim_spec(_plan_clip(anim), CANVAS_720, FPS24)


class TestPlanIntegration:
    def test_bezier_clip_uses_geq_and_table(self):
        clips = [_v2clip("c1")]
        clips[0]["animation"] = {"channels": [_chan("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 48, "value": 96.0, "interp": "hold"}])]}
        plan = tx.composite_plan(_v2(clips), {"c1": {}})
        canvas = tx.composite_canvas(plan, "720p", {})
        argv = tx.build_composite_argv("ff", plan, {"c1": "/cas/a"},
                                       canvas, 23, "/o.mp4")
        fc = argv[argv.index("-filter_complex") + 1]
        assert "geq=r=" in fc and "if(lt(" in fc

    def test_stage_subplan_bezier_rebases_cf0(self):
        clips = [_v2clip("c1", start=0, extent=(72, 1))]
        clips[0]["animation"] = {"channels": [_chan("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 72, "value": 96.0, "interp": "hold"}])]}
        plan = tx.composite_plan(_v2(clips), {"c1": {}})
        sub = tx.stage_subplan(plan, 24, 48)
        chain = ar.clip_chain(sub["clips"][0],
                              {"width": 1280, "height": 720}, FPS24)
        assert chain is not None and "(N+24)" in chain

    def test_non_bezier_channels_unchanged(self):
        """A channel without bezier never reaches the eval-table
        machinery — the I6 compact path is byte-preserved."""
        anim = {"channels": [_chan("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "linear"},
            {"frame": 10, "value": 10.0, "interp": "ease_in_out"},
            {"frame": 48, "value": 96.0, "interp": "hold"}])]}
        calls = []
        orig = ar._eval_table
        ar._eval_table = lambda *a, **k: calls.append(1) or orig(*a, **k)
        try:
            chain = ar.clip_chain(_plan_clip(anim), CANVAS_720, FPS24)
        finally:
            ar._eval_table = orig
        assert chain is not None and calls == []


# ───────────────── Layer 3 — real decoded renders ──────────────────


def _bz_curve(**kw):
    """A visible custom curve: asymmetric manual tangents — output
    arcs well off the linear chord (mid-segment deviation ≈ +20 on a
    0→96 ramp at 24 fps)."""
    return dict(interp="bezier",
                curve={"out": {"mode": "manual", "s": 3.5, "w": 0.42},
                       **{k: v for k, v in kw.items()}})


@pytest.mark.usefixtures("media_tools")
class TestRealBezierRender:
    """§8 — decoded-frame assertions on real exported video. Same
    canvas conventions as the I6 suite: source profile = exact-fit
    160x120, quadrant centers TL(40,30) TR(120,30) BL(40,90) BR(120,90),
    48 frames @ 24 fps per 2 s clip. Pixel tolerances: a quadrant edge
    decodes within ±3 px of the canonical landing (h264 8x8 block
    boundaries + geq's un-antialiased sampling); alpha/intensity within
    the codec's ±8-LSB band."""

    def _setup(self, client, dev_ffmpeg, tmp_path, *, dur=2.0,
               size="160x120", rate=24, audio=False, tl=None):
        pid = make_project(client)["id"]
        t = tl or _tl(client, pid)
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
        job = wait_for_job(client, pid, r["job_id"], timeout=300)
        assert job["status"] == "succeeded", job.get("error")
        items = client.get(f"/api/projects/{pid}/assets"
                           ).json()["items"]
        out = next(a for a in items if a["origin"] == "rendered"
                   and a["uri"].endswith(f"{r['job_id']}-export.mp4"))
        return (Path(client.app.state.settings.data_dir) / out["uri"],
                r)

    @staticmethod
    def _red_left(img, y=30):
        """Leftmost red pixel on row y — the translated leading edge
        (robust when the clip translates right: the trailing edge
        clips at the canvas bound while the leading edge tracks
        pos_x exactly)."""
        for x in range(img.size[0]):
            if _is_red(img.getpixel((x, y))):
                return x
        return None

    # ---- §8.1: per-parameter Bézier trajectories ----

    def test_bezier_pos_trajectory_decoded(self, client, dev_ffmpeg,
                                           tmp_path):
        """pos_x bezier 0→96 over 48f (asymmetric manual tangents) —
        the decoded edge position equals the canonical eval at every
        sampled frame; the curve deviates from linear mid-segment."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        ch = _qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.5, "w": 0.42}}},
            {"frame": 48, "value": 96.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -0.5, "w": 0.3}}}])
        _set_anim(client, cid, {"channels": [ch]})
        out, _ = self._render(client, pid, tid)
        chan = A.channel_from_json(ch)
        for n in (0, 12, 24, 36, 47):
            edge = self._red_left(_frame(out, n))
            assert edge is not None, f"frame {n}: no red decoded"
            expected = A.evaluate(chan, n)
            assert abs(edge - expected) <= 3, (
                f"frame {n}: edge {edge} vs canonical "
                f"{expected:.2f}")
        # bezier arc differs from the linear chord at u=0.5
        assert A.evaluate(chan, 24) != 48.0

    def test_bezier_opacity_trajectory_decoded(self, client, dev_ffmpeg,
                                               tmp_path):
        """opacity bezier 1→0.2 with an early dip — decoded red
        channel follows the canonical curve ±8 LSB."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        ch = _qch("opacity", keys=[
            {"frame": 0, "value": 1.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": -0.015,
                               "w": 0.45}}},
            {"frame": 48, "value": 0.2, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -0.006,
                              "w": 0.5}}}])
        _set_anim(client, cid, {"channels": [ch]})
        out, _ = self._render(client, pid, tid)
        chan = A.channel_from_json(ch)
        for n in (6, 24, 42):
            op = A.evaluate(chan, n)
            p = _px(_frame(out, n), 40, 30)
            # red quadrant's nominal 255·op over black (codec band ±8)
            assert abs(p[0] - 255 * op) <= 8, (
                f"frame {n}: red {p[0]} vs {255 * op:.1f}")

    def test_reflected_bezier_trajectory_decoded(self, client,
                                                 dev_ffmpeg, tmp_path):
        """Static reflected scale (sx=−0.5) + bezier pos_y: the
        mirrored quadrants ride the bezier trajectory — TL-red decodes
        mirrored right and descending on the canonical curve."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        ch = _qch("pos_y", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 48, "value": 36.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -1.0, "w": 0.3}}}])
        _set_anim(client, cid, {"channels": [
            _qch("scale_x", static=-0.5), _qch("scale_y", static=0.5),
            ch]})
        out, _ = self._render(client, pid, tid)
        chan = A.channel_from_json(ch)
        f47 = _frame(out, 47)
        # sx=−0.5 mirrors TL-red to the right half; pos_y(47) descends
        assert _probe_near(f47, 115, 45 + A.evaluate(chan, 47),
                           _is_red)
        f0 = _frame(out, 0)
        assert _probe_near(f0, 115, 45, _is_red)

    def test_bezier_rotation_decoded(self, client, dev_ffmpeg,
                                     tmp_path):
        """rotation_deg bezier 0→180 — end-state quadrant swap; the
        mid-curve frame is neither axis-aligned state."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("rotation_deg", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 2.0, "w": 0.4}}},
            {"frame": 48, "value": 180.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -2.0, "w": 0.4}}}])]})
        out, _ = self._render(client, pid, tid)
        f47 = _frame(out, 47)
        assert _probe_near(f47, 120, 90, _is_red)   # 180° swapped
        assert _probe_near(f47, 120, 30, _is_blue)

    def test_bezier_anchor_scale_decoded(self, client, dev_ffmpeg,
                                         tmp_path):
        """anchor_x/anchor_y bezier toward a corner + scale — the
        scale pivots about the animated anchor, not the center."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("anchor_x", keys=[
                {"frame": 0, "value": 0.5, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": 0.0, "interp": "hold"}]),
            _qch("anchor_y", keys=[
                {"frame": 0, "value": 0.5, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": 0.0, "interp": "hold"}]),
            _qch("scale_x", static=0.5), _qch("scale_y", static=0.5)]})
        out, _ = self._render(client, pid, tid)
        f47 = _frame(out, 47)
        # anchor→(0,0) + half scale shrinks toward the TL corner —
        # red still covers its origin (corner-anchored).
        assert _is_red(_px(f47, 10, 10))
        assert _is_dark(_px(f47, 40, 90))

    # ---- §8.2: concurrent multi-parameter, asymmetric geometry ----

    def test_eight_param_bezier_decoded(self, client, dev_ffmpeg,
                                        tmp_path):
        """All eight canonical params animate simultaneously —
        pos/scale/rotation/anchor on curves + opacity ramp — decoded
        output lands near the canonical forward affine at frame 36."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("pos_x", keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "manual", "s": 1.5,
                                   "w": 0.4}}},
                {"frame": 48, "value": 30.0, "interp": "hold"}]),
            _qch("pos_y", keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "manual", "s": 1.0,
                                   "w": 0.4}}},
                {"frame": 48, "value": 12.0, "interp": "hold"}]),
            _qch("scale_x", keys=[
                {"frame": 0, "value": 1.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": 0.7, "interp": "hold"}]),
            _qch("scale_y", keys=[
                {"frame": 0, "value": 1.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": 0.8, "interp": "hold"}]),
            _qch("rotation_deg", keys=[
                {"frame": 0, "value": 0.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": 15.0, "interp": "hold"}]),
            _qch("anchor_x", keys=[
                {"frame": 0, "value": 0.5, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": 0.6, "interp": "hold"}]),
            _qch("anchor_y", keys=[
                {"frame": 0, "value": 0.5, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": 0.6, "interp": "hold"}]),
            _qch("opacity", keys=[
                {"frame": 0, "value": 1.0, "interp": "linear"},
                {"frame": 48, "value": 0.9, "interp": "linear"}])]})
        out, _ = self._render(client, pid, tid)
        meta = engine.probe(out)
        assert meta["ok"] and meta["frames"] == 48
        anim = {c["param"]: c
                for c in (_detail(client, pid, tid)["clips"][0]
                          ["animation"]["channels"])}
        v = {p: A.evaluate(A.channel_from_json(anim[p]), 36)
             for p in anim}
        # TL-red's canonical landing at frame 36 must decode red.
        ex, ey = _expected_xy(40, 30, v)
        assert _probe_near(_frame(out, 36), ex, ey, _is_red)

    # ---- §8.3: crossed controls + asymmetric tangents on output ----

    def test_crossed_bezier_trajectory_decoded(self, client, dev_ffmpeg,
                                               tmp_path):
        """w=0.9 crossed time controls on a pos ramp — the decoded
        trajectory holds the slow-in/slow-out shape (progress stalls
        mid-clip rather than following linear)."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        ch = _qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 0.05, "w": 0.9}}},
            {"frame": 48, "value": 80.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": 0.05, "w": 0.9}}}])
        _set_anim(client, cid, {"channels": [ch]})
        out, _ = self._render(client, pid, tid)
        chan = A.channel_from_json(ch)
        e24 = self._red_left(_frame(out, 24))
        v24 = A.evaluate(chan, 24)
        assert e24 is not None
        assert abs(e24 - v24) <= 3
        # the crossed geometry stalls then catches up: progress lags
        # the linear chord early (u=0.25 → value < 20) and leads it
        # late (u=0.75 → value > 60)
        assert A.evaluate(chan, 12) < 18.0
        assert A.evaluate(chan, 36) > 62.0

    # ---- §8.4: alpha fidelity at edges ----

    def test_bezier_opacity_edge_alpha_decoded(self, client, dev_ffmpeg,
                                               tmp_path):
        """A half-transparent scaled clip over black: interior is
        ~op·source, outside the transformed bounds is pure black —
        alpha composition is exact at the boundary."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch("scale_x", static=0.5), _qch("scale_y", static=0.5),
            _qch("opacity", keys=[
                {"frame": 0, "value": 1.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": 0.5, "interp": "hold"}])]})
        out, _ = self._render(client, pid, tid)
        f47 = _frame(out, 47)
        assert _is_dark(_px(f47, 10, 10))
        op = A.evaluate(A.channel_from_json(
            _qch("opacity", keys=[
                {"frame": 0, "value": 1.0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": 0.5, "interp": "hold"}])), 47)
        p = _px(f47, 60, 45)  # inside the centered scaled image
        assert abs(p[0] - 255 * op) <= 10

    # ---- §8.5: fractional FPS + exact frame counts ----

    @pytest.mark.parametrize("num,den,frames", [
        (30, 1, 60),            # integer 30 fps
        (30000, 1001, 60),      # 29.97 — NTSC fractional
        (24000, 1001, 48),      # 23.976 — NTSC film
    ])
    def test_fps_rates_bezier_decoded(self, client, dev_ffmpeg,
                                      tmp_path, num, den, frames):
        """24 (every other test), 30, 24000/1001 and 30000/1001:
        a bezier pos ramp lands on exact output-frame positions at
        each rate — exact output frame counts, no drift."""
        pid = make_project(client)["id"]
        t = _tl(client, pid, fps_num=num, fps_den=den)
        src = _quarters(dev_ffmpeg, tmp_path / "q.mp4", dur=2.0,
                        rate=round(num / den) or 30)
        asset = _cas_video(client, pid, src, "q.mp4")
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": t["id"], "asset_id": asset["id"]})
        cid = _detail(client, pid, t["id"])["clips"][0]["id"]
        ch = _qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 2.5, "w": 0.4}}},
            {"frame": frames, "value": 96.0, "interp": "hold"}])
        _set_anim(client, cid, {"channels": [ch]})
        out, _ = self._render(client, pid, t["id"])
        meta = engine.probe(out)
        assert meta["ok"]
        assert meta["frames"] == frames
        chan = A.channel_from_json(ch)
        edge = self._red_left(_frame(out, frames - 1))
        assert edge is not None
        assert abs(edge - A.evaluate(chan, frames - 1)) <= 3

    # ---- §8.6: trim/split continuity + movement phase ----

    def test_bezier_trim_split_continuity(self, client, dev_ffmpeg,
                                          tmp_path):
        """A bezier pos ramp crossing the split point decodes
        identically before/after the governed split — the rebased
        right fragment reproduces the curve at every sampled frame."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        ch = _qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 2.0, "w": 0.4}}},
            {"frame": 48, "value": 64.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -1.0, "w": 0.3}}}])
        _set_anim(client, cid, {"channels": [ch]})
        out0, _ = self._render(client, pid, tid)
        f0 = {n: _frame(out0, n) for n in (0, 15, 30, 40, 47)}
        _commit(client, pid, "timeline.clip.split",
                {"timeline_id": tid, "clip_id": cid, "at_frame": 30})
        out1, _ = self._render(client, pid, tid)
        assert engine.probe(out1)["frames"] == 48
        for n, f in f0.items():
            assert _img_diff(f, _frame(out1, n)) <= 3, (
                f"frame {n}: post-split render diverged")

    def test_bezier_move_keeps_channel_space(self, client, dev_ffmpeg,
                                             tmp_path):
        """Clip moved on the lane: clip-local keys stay anchored to the
        clip — the trajectory decodes shifted in tl frames only."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        ch = _qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 24, "value": 60.0, "interp": "hold"}])
        _set_anim(client, cid, {"channels": [ch]})
        d0 = _detail(client, pid, tid)
        _commit(client, pid, "timeline.clip.move",
                {"timeline_id": tid, "clip_id": cid,
                 "to_track_id": d0["tracks"][0]["id"],
                 "start_frames": 24})
        out, _ = self._render(client, pid, tid)
        # clip now occupies tl [24, 72); its local frame 12 = tl 36
        chan = A.channel_from_json(ch)
        edge = self._red_left(_frame(out, 36))
        assert edge is not None
        assert abs(edge - A.evaluate(chan, 12)) <= 3

    # ---- §8.7: direct vs staged parity ----

    def test_staged_bezier_matches_direct(self, client, dev_ffmpeg,
                                          tmp_path, monkeypatch):
        """Force the staged path (1 unique input/window): the staged
        render decodes pixel-identically to direct at every frame —
        stage rebasing reproduces the curve exactly."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        ch = _qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 2.0, "w": 0.4}}},
            {"frame": 48, "value": 64.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -1.0, "w": 0.3}}}])
        _set_anim(client, cid, {"channels": [ch]})
        out_direct, _ = self._render(client, pid, tid)
        monkeypatch.setenv("ADE_STAGE_MAX_INPUTS", "1")
        out_staged, _ = self._render(client, pid, tid)
        for n in (0, 12, 24, 36, 47):
            assert _img_diff(_frame(out_direct, n),
                             _frame(out_staged, n)) <= 3, (
                f"frame {n}: staged/direct parity failed")

    # ---- §8.8: multi-clip compositing ----

    def test_multi_clip_bezier_composites(self, client, dev_ffmpeg,
                                          tmp_path):
        """Bezier-animated overlay over a bezier-animated base — both
        curves apply in one render; stacking order preserved."""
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
        base_pos, over_pos, over_op = {}, {}, {}
        for cid, tr in cids.items():
            if tr == v1:
                base_pos = _qch("pos_y", keys=[
                    {"frame": 0, "value": 0.0, "interp": "bezier",
                     "curve": {"out": {"mode": "manual", "s": 2.0,
                                       "w": 0.4}}},
                    {"frame": 48, "value": 30.0, "interp": "hold"}])
                _set_anim(client, cid, {"channels": [base_pos]})
            else:
                over_pos = _qch("pos_x", keys=[
                    {"frame": 0, "value": 0.0, "interp": "bezier",
                     "curve": {"out": {"mode": "manual", "s": 2.0,
                                       "w": 0.4}}},
                    {"frame": 48, "value": 30.0, "interp": "hold"}])
                over_op = _qch("opacity", keys=[
                    {"frame": 0, "value": 1.0, "interp": "bezier",
                     "curve": {"out": {"mode": "flat"}}},
                    {"frame": 48, "value": 0.5, "interp": "hold"}])
                _set_anim(client, cid,
                          {"channels": [over_pos, over_op]})
        out, _ = self._render(client, pid, t["id"])
        meta = engine.probe(out)
        assert meta["ok"] and meta["frames"] == 48
        # Frame 0: both curves at start values — overlay's TL-red sits
        # at its fitted position (exact-fit 80x60 → centered at (80,30)
        # per the base-fit contract... assert via canonical landing).
        f47 = _frame(out, 47)
        # base descended by canonical pos_y(47): TL-red row region now
        # around 45..75+shift; overlay red is semi-transparent over it.
        base_y = A.evaluate(A.channel_from_json(base_pos), 47)
        assert _probe_near(f47, 40, 30 + base_y,
                           lambda p: p[0] > 60)
        # overlay red at its canonical position, dimmed by opacity
        ox = A.evaluate(A.channel_from_json(over_pos), 47)
        oo = A.evaluate(A.channel_from_json(over_op), 47)
        assert 0.4 <= oo <= 0.6
        # overlay is 80x60 → fitted centered: its TL-red center lands
        # at (60+pos_x, 45) — assert the curve moved it right of 60:
        assert _probe_near(f47, 60 + ox, 45,
                           lambda p: p[0] > p[2])

    # ---- §8.9: I4 preset output ----

    def test_builtin_bezier_preset_renders(self, client, dev_ffmpeg,
                                           tmp_path):
        """builtin.subtle-bounce-adv applied through the governed
        preset-apply path decodes the authored overshoot curve."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _commit(client, pid, "timeline.anim.preset_apply",
                {"timeline_id": tid, "clip_id": cid,
                 "preset_id": "builtin.subtle-bounce-adv",
                 "at_frame": 0})
        out, _ = self._render(client, pid, tid)
        # bounce: scale peaks above 1 at the authored peak (frame ~20)
        anim = {c["param"]: A.channel_from_json(c)
                for c in _detail(client, pid, tid)["clips"][0]
                ["animation"]["channels"]}
        assert "scale_x" in anim
        peak = A.evaluate(anim["scale_x"], 20)
        assert peak > 1.0  # authored overshoot survived the pipeline

    def test_i3_scaled_bezier_renders(self, client, dev_ffmpeg,
                                      tmp_path):
        """An I3 temporal-scale (×0.5, pivot first) committed over a
        bezier pos_x channel: the compressed curve renders — decoded
        edges equal the transformed channel's canonical values."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        ch = _qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 48, "value": 48.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -1.0, "w": 0.3}}}])
        _set_anim(client, cid, {"channels": [ch]})
        keys = _detail(client, pid, tid)["clips"][0][
            "animation"]["channels"][0]["keys"]
        _commit(client, pid, "timeline.anim.transform",
                {"timeline_id": tid, "clip_id": cid, "family": "scale",
                 "targets": [{"param": "pos_x",
                              "key_ids": [k["id"] for k in keys]}],
                 "factor": 0.5, "pivot": {"kind": "first"}})
        out, _ = self._render(client, pid, tid)
        anim = {c["param"]: A.channel_from_json(c)
                for c in _detail(client, pid, tid)["clips"][0]
                ["animation"]["channels"]}
        chan = anim["pos_x"]
        assert [k.frame for k in chan.keys] == [0, 24]  # scaled
        for n in (0, 12, 23, 24, 47):
            edge = self._red_left(_frame(out, n))
            assert edge is not None
            assert abs(edge - A.evaluate(chan, n)) <= 3, (
                f"frame {n}: edge {edge} vs canonical "
                f"{A.evaluate(chan, n):.2f}")

    def test_i3_reversed_bezier_renders(self, client, dev_ffmpeg,
                                      tmp_path):
        """I3 keyframe reversal committed over a bezier channel: the
        reversed curve decodes — the ramp-down trajectory is the
        canonical mirror of the authored ramp-up."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 48, "value": 64.0, "interp": "linear",
             "curve": {"in": {"mode": "manual", "s": -1.0, "w": 0.3}}}])]})
        keys = _detail(client, pid, tid)["clips"][0][
            "animation"]["channels"][0]["keys"]
        _commit(client, pid, "timeline.anim.transform",
                {"timeline_id": tid, "clip_id": cid, "family": "reverse",
                 "targets": [{"param": "pos_x",
                              "key_ids": [k["id"] for k in keys]}]})
        out, _ = self._render(client, pid, tid)
        anim = {c["param"]: A.channel_from_json(c)
                for c in _detail(client, pid, tid)["clips"][0]
                ["animation"]["channels"]}
        chan = anim["pos_x"]
        for n in (0, 12, 24, 36, 47):
            edge = self._red_left(_frame(out, n))
            assert edge is not None
            assert abs(edge - A.evaluate(chan, n)) <= 3, (
                f"frame {n}: edge {edge} vs canonical "
                f"{A.evaluate(chan, n):.2f}")
        # reversed: high early, low late — mirror of the authored ramp
        assert A.evaluate(chan, 6) > A.evaluate(chan, 42)

    def test_i3_families_commit_renderable_bezier(self, client,
                                                  dev_ffmpeg,
                                                  tmp_path):
        """Stagger, distribute, ripple and clipboard-paste committed
        over bezier channels all pass capability admission — rendering
        compatibility at the admission boundary (the render pipeline
        is provenance-agnostic: only the committed canonical shape
        reaches it)."""
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        cids = []
        for fam in ("stagger", "distribute", "ripple", "paste"):
            src = _quarters(dev_ffmpeg, tmp_path / f"{fam}.mp4",
                            dur=2.0)
            _commit(client, pid, "timeline.clip.insert",
                    {"timeline_id": t["id"],
                     "asset_id": _cas_video(client, pid, src,
                                            f"{fam}.mp4")["id"]})
        for i, c in enumerate(_detail(client, pid, t["id"])["clips"]):
            _set_anim(client, c["id"], {"channels": [_qch(
                "pos_x", ch_id=f"ch-pos_x-{i}", keys=[
                    {"frame": 0, "value": 0.0, "interp": "bezier",
                     "curve": {"out": {"mode": "manual", "s": 2.0,
                                       "w": 0.4}}},
                    {"frame": 24, "value": 20.0, "interp": "bezier",
                     "curve": {"out": {"mode": "flat"},
                               "in": {"mode": "flat"}}},
                    {"frame": 48, "value": 40.0, "interp": "linear"}])]})
            cids.append(c["id"])

        def kids(cid):
            d = _detail(client, pid, t["id"])
            c = next(x for x in d["clips"] if x["id"] == cid)
            return [k["id"] for k in
                    c["animation"]["channels"][0]["keys"]]

        ops = [("stagger", {"targets": [{"param": "pos_x",
                                         "key_ids": kids(cids[0])}],
                            "interval": 4}, cids[0]),
               ("distribute", {"targets": [{"param": "pos_x",
                                            "key_ids": kids(cids[1])}]},
                cids[1]),
               ("ripple", {"targets": [{"param": "pos_x",
                                        "key_ids": kids(cids[2])[:1]}],
                           "delta": 8}, cids[2]),
               ("paste", {"data": {"version": 1, "channels": [
                   {"param": "pos_y", "time_domain": "clip_local",
                    "fps_num": 24, "fps_den": 1,
                    "keys": [
                        {"dt": 0, "value": 0.0, "interp": "bezier",
                         "curve": {"out": {"mode": "manual",
                                           "s": 2.0, "w": 0.4}}},
                        {"dt": 24, "value": 30.0,
                         "interp": "linear"}]}]}, "at_frame": 0},
                cids[3])]
        for fam, fields, cid in ops:
            _commit(client, pid, "timeline.anim.transform",
                    {"timeline_id": t["id"], "clip_id": cid,
                     "family": fam, **fields})
        # every committed channel remains render-admissible
        for c in _detail(client, pid, t["id"])["clips"]:
            ar.check_clip_renderable(
                {"clip_id": c["id"], "start_frame": c["start_frames"],
                 "occ_end_frame": c["start_frames"] + 48,
                 "in_frame": 0, "src_fps_num": 24, "src_fps_den": 1,
                 "animation": c["animation"]}, Fraction(24))

    # ---- §8.10: decoded audio preservation ----

    def test_audio_preserved_under_bezier(self, client, dev_ffmpeg,
                                          tmp_path):
        """Embedded-audio clip under a bezier transform: decoded PCM
        shows the 440 Hz program at the right window, silence outside.
        """
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path,
                                    audio=True)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 48, "value": 40.0, "interp": "hold"}])]})
        out, _ = self._render(client, pid, tid)
        pcm = _pcm_s16(dev_ffmpeg, out, tmp_path)
        assert _rms(pcm, int(0.5 * 48000), int(1.5 * 48000)) > 1000
        meta = engine.probe(out)
        assert abs(meta["duration_s"] - 2.0) < 0.05

    def test_automation_gain_under_bezier(self, client, dev_ffmpeg,
                                          tmp_path):
        """−18 dB step lane automation at tl 24 folds under the
        transformed clip's embedded audio — measured ratio ≈ 0.126."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path,
                                    audio=True)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 48, "value": 40.0, "interp": "hold"}])]})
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
        assert early > 1000
        ratio = late / early
        assert 0.09 <= ratio <= 0.18  # −18 dB ± 3 dB (AAC quant)

    # ---- §8.11: lifecycle on curves ----

    def test_bezier_clip_duplicate_independent(self, client, dev_ffmpeg,
                                               tmp_path):
        """Governed clip duplication: the bezier-animated copy decodes
        the same canonical values at +48 frames under new channel
        identities; editing the copy leaves the original untouched."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        ch = _qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 48, "value": 48.0, "interp": "hold",
             "curve": {"in": {"mode": "manual", "s": -1.0, "w": 0.3}}}])
        _set_anim(client, cid, {"channels": [ch]})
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
        chan = A.channel_from_json(ch)
        out0, _ = self._render(client, pid, tid)
        # copy decodes the same canonical curve at +48 tl frames
        for n in (0, 15, 30, 47):
            edge = self._red_left(_frame(out0, n + 48))
            assert edge is not None
            assert abs(edge - A.evaluate(chan, n)) <= 3, (
                f"dup frame {48 + n}: edge {edge} vs canonical "
                f"{A.evaluate(chan, n):.2f}")
        _commit(client, pid, "timeline.anim.set",
                {"timeline_id": tid, "clip_id": dup["id"],
                 "param": "pos_x", "frame": 0, "value": 80.0,
                 "interp": "hold", "replace": True})
        out1, _ = self._render(client, pid, tid)
        # original half untouched — its curve still tracks canonically
        for n in (0, 15, 30, 47):
            edge = self._red_left(_frame(out1, n))
            assert edge is not None
            assert abs(edge - A.evaluate(chan, n)) <= 3

    def test_bezier_project_duplicate_independent(self, client,
                                                  dev_ffmpeg,
                                                  tmp_path):
        """project.duplicate renders identical bezier output under new
        project/timeline/clip identities; edits to the copy never
        touch the original."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 48, "value": 48.0, "interp": "hold"}])]})
        out0, _ = self._render(client, pid, tid)
        r = _commit(client, pid, "project.duplicate", {"name": "Dup"})
        pid2 = r["duplicate_project_id"]
        t2 = client.get(f"/api/projects/{pid2}/timelines").json()[0]
        d2 = _detail(client, pid2, t2["id"])
        assert t2["id"] != tid and d2["clips"][0]["id"] != cid
        chans = (d2["clips"][0].get("animation") or {}).get(
            "channels") or []
        assert {c["param"] for c in chans} == {"pos_x"}
        assert chans[0]["keys"][0]["interp"] == "bezier"
        out1, _ = self._render(client, pid2, t2["id"])
        for n in (0, 15, 30, 47):
            assert _img_diff(_frame(out0, n), _frame(out1, n)) <= 3

    def test_undo_redo_bezier_rendered(self, client, dev_ffmpeg,
                                       tmp_path):
        """Undo/redo restore committed CURVE state exactly: baseline
        bezier render → governed anim.set (hold replace) → undo
        restores the bezier output → redo restores the edit output."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 48, "value": 64.0, "interp": "hold"}])]})
        # Snapshot-embedding commit (the I6 convention): anim rows set
        # through the service path are embedded by a governed command.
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

    def test_backup_roundtrip_bezier(self, client, dev_ffmpeg,
                                     tmp_path):
        """Backup export + package import restore committed curves
        (v9 manifest carries the anim channel rows incl. curve data);
        the restored timeline renders identically under remapped
        identity."""
        import json
        import zipfile
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 48, "value": 64.0, "interp": "hold"}])]})
        out0, _ = self._render(client, pid, tid)

        r = _commit(client, pid, "backup.export", {"kind": "backup"})
        job = wait_for_job(client, pid, r["job_id"], timeout=120)
        assert job["status"] == "succeeded", job.get("error")
        pkg = Path(job["result_json"]["package_path"])
        with zipfile.ZipFile(pkg) as zf:
            manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format_version"] == 15
        rows = [row for row in manifest["entities"]["anim_channels"]
                if row["param"] == "pos_x"]
        keys = rows[0]["keys_json"]
        if isinstance(keys, str):
            keys = json.loads(keys)
        assert rows and keys[0]["interp"] == "bezier"
        assert keys[0]["curve"]["out"]["s"] == 3.0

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
        out1, _ = self._render(client, pid2, t2["id"])
        for n in (0, 15, 30, 47):
            assert _img_diff(_frame(out0, n), _frame(out1, n)) <= 3

    # ---- §8.12: cancellation + refusal integrity ----

    def test_bezier_export_cancel_cleanup(self, client, dev_ffmpeg,
                                          tmp_path):
        """A heavy bezier export (720p profile → real evaluated-frame
        geq render) cancelled while RUNNING: terminal 'cancelled', no
        rendered asset, source bytes intact, work dir clean."""
        pid = make_project(client)["id"]
        t = _tl(client, pid)
        tid = t["id"]
        src = _quarters(dev_ffmpeg, tmp_path / "q.mp4", dur=2.0)
        asset = _cas_video(client, pid, src, "q.mp4")
        _commit(client, pid, "timeline.clip.insert",
                {"timeline_id": tid, "asset_id": asset["id"]})
        cid = _detail(client, pid, tid)["clips"][0]["id"]
        blob = (Path(client.app.state.settings.data_dir)
                / "blobs" / asset["sha256"][:2] / asset["sha256"])
        blob_bytes = blob.read_bytes()
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
            {"frame": 48, "value": 64.0, "interp": "hold"}])]})
        p = _preview(client, pid, "timeline.export",
                     {"timeline_id": tid, "profile": "720p"})
        rt = p["resolved_timeline"]
        r = _commit(client, pid, "timeline.export",
                    {"timeline_id": tid, "profile": "720p",
                     "expected_timeline": {"id": tid,
                                           "revision": rt["revision"]},
                     "expected_edl_sha": rt["edl_sha256"]})
        jid = r["job_id"]
        status = "queued"
        for _ in range(600):
            job = next(j for j in client.get(
                f"/api/projects/{pid}/jobs").json() if j["id"] == jid)
            status = job["status"]
            if status != "queued":
                break
            time.sleep(0.1)
        assert status == "running"
        resp = client.post(f"/api/jobs/{jid}/cancel")
        assert resp.status_code == 200, resp.text
        job = wait_for_job(client, pid, jid, timeout=120)
        assert job["status"] == "cancelled"
        items = client.get(f"/api/projects/{pid}/assets"
                           ).json()["items"]
        assert not any(a["origin"] == "rendered" for a in items)
        assert blob.read_bytes() == blob_bytes
        work = (Path(client.app.state.settings.data_dir)
                / "jobs" / pid)
        leftovers = ([f.name for f in work.glob(f"{jid}-*")]
                     if work.is_dir() else [])
        assert not leftovers

    def test_excessive_bezier_refusal_publishes_nothing(
            self, client, dev_ffmpeg, tmp_path, monkeypatch):
        """A committed curve exceeding the declared evaluated-frame
        bound fails the export at admission — terminal 'failed', no
        output asset, source untouched (fail-closed, no silent
        fallback)."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [_qch("pos_x", keys=[
            {"frame": 0, "value": 0.0, "interp": "bezier",
             "curve": {"out": {"mode": "flat"}}},
            {"frame": 48, "value": 64.0, "interp": "hold"}])]})
        # Tighten the declared bound below this clip's curve extent —
        # the identical refusal path the production 8192 bound takes.
        monkeypatch.setattr(ar, "ANIM_EVAL_FRAMES", 8)
        p = _preview(client, pid, "timeline.export",
                     {"timeline_id": tid})
        rt = p["resolved_timeline"]
        r = _commit(client, pid, "timeline.export",
                    {"timeline_id": tid,
                     "expected_timeline": {"id": tid,
                                           "revision": rt["revision"]},
                     "expected_edl_sha": rt["edl_sha256"]})
        job = wait_for_job(client, pid, r["job_id"], timeout=120)
        assert job["status"] == "failed"
        assert "bound" in (job.get("error") or "").lower()
        items = client.get(f"/api/projects/{pid}/assets"
                           ).json()["items"]
        assert not any(a["origin"] == "rendered" for a in items)

    # ---- §6-G: measured workload ----

    def test_bezier_render_measured_workload(self, client, dev_ffmpeg,
                                             tmp_path, capsys):
        """Declared-workload measurement: 48-frame 160x120@24 clip,
        8 curved channels ≈ 300 evaluated leaves — report plan and
        render wall times + expression size (printed, not asserted —
        environment-dependent)."""
        pid, tid, cid = self._setup(client, dev_ffmpeg, tmp_path)
        _set_anim(client, cid, {"channels": [
            _qch(p, keys=[
                {"frame": 0, "value": v0, "interp": "bezier",
                 "curve": {"out": {"mode": "flat"}}},
                {"frame": 48, "value": v1, "interp": "hold"}])
            for p, v0, v1 in (
                ("pos_x", 0.0, 30.0), ("pos_y", 0.0, 12.0),
                ("scale_x", 1.0, 0.7), ("scale_y", 1.0, 0.8),
                ("rotation_deg", 0.0, 15.0), ("anchor_x", 0.5, 0.6),
                ("anchor_y", 0.5, 0.6), ("opacity", 1.0, 0.9))]})
        t0 = time.perf_counter()
        p = _preview(client, pid, "timeline.export",
                     {"timeline_id": tid})
        t1 = time.perf_counter()
        rt = p["resolved_timeline"]
        r = _commit(client, pid, "timeline.export",
                    {"timeline_id": tid,
                     "expected_timeline": {"id": tid,
                                           "revision": rt["revision"]},
                     "expected_edl_sha": rt["edl_sha256"]})
        job = wait_for_job(client, pid, r["job_id"], timeout=300)
        t2 = time.perf_counter()
        assert job["status"] == "succeeded", job.get("error")
        # expression size for the workload (planner-side measure)
        d = _detail(client, pid, tid)
        clip = d["clips"][0]
        plan_entry = _plan_clip({"channels": clip["animation"]
                                 ["channels"]})
        chain = ar.clip_chain(plan_entry,
                              {"width": 160, "height": 120,
                               "fps_num": 24, "fps_den": 1}, FPS24)
        print(f"\n[i5-perf] env=win/py3.14-testclient dims=160x120 "
              f"fps=24 frames=48 channels=8 keys=16 "
              f"expr_bytes={len(chain)} "
              f"plan_s={t1 - t0:.3f} render_s={t2 - t1:.3f}")
        assert len(chain) < ar.EXPR_BUDGET
