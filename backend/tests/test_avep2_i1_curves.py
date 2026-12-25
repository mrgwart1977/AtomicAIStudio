"""AVEP-2-I1 — advanced interpolation contract tests.

Covers the canonical cubic-Bézier curve model: per-endpoint tangent
metadata (mode/s/w), the tangent engine (manual/unified/auto/linear/
flat), the deterministic frame→parameter solver, continuous-domain
segment validation (bounds, scale zero-crossing, monotonic time via
w ∈ [0,1]), the easing registry, governed editing (anim.curve op,
unified linkage propagation, staged preview refusal, auto-tangent
recompute reporting), lifecycle preservation, and the fail-closed
render admission gate.
"""
import pytest

from app.domain import animation as A
from app.domain import anim_render
from tests.conftest import make_project
from tests.test_avep1_i2_animation import _set_anim
from tests.test_avep1_i3_animation_commands import (
    _channels, _clip, _embed, _seed)
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _tl


def _chan(keys, param="pos_x", domain="clip_local", **kw):
    return A.Channel(param=param, time_domain=domain, enabled=True,
                     static_value=None, keys=tuple(keys), id="c", **kw)


def _approx(got, expected):
    assert got == pytest.approx(expected, abs=A.ABS_TOL, rel=A.REL_TOL)


# ── Contract: interp vocabulary + tangent engine ─────────────────────

def test_interp_modes_include_bezier():
    assert "bezier" in A.INTERP_MODES
    assert set(A.TANGENT_MODES) == {
        "manual", "unified", "auto", "linear", "flat"}


def test_eval_bezier_linear_equivalence():
    ch = _chan([
        A.Keyframe(0, 0.0, "bezier",
                   {"out": {"mode": "manual", "s": 1.0, "w": 1 / 3}}),
        A.Keyframe(10, 10.0, "hold",
                   {"in": {"mode": "manual", "s": 1.0, "w": 1 / 3}})])
    for f in range(11):
        _approx(A.evaluate(ch, f), float(f))


def test_eval_bezier_flat_matches_smoothstep():
    bez = _chan([A.Keyframe(0, 0.0, "bezier", {"out": {"mode": "flat"}}),
                 A.Keyframe(10, 10.0, "hold", {"in": {"mode": "flat"}})])
    eio = _chan([A.Keyframe(0, 0.0, "ease_in_out"),
                 A.Keyframe(10, 10.0, "hold")])
    for f in range(11):
        _approx(A.evaluate(bez, f), A.evaluate(eio, f))


def test_eval_bezier_endpoints_exact():
    ch = _chan([A.Keyframe(0, 3.0, "bezier", {"out": {"mode": "flat"}}),
                A.Keyframe(10, -2.0, "hold", {"in": {"mode": "flat"}})])
    assert A.evaluate(ch, 0) == 3.0
    assert A.evaluate(ch, 10) == -2.0
    assert A.evaluate(ch, 11) == -2.0


def test_resolve_tangent_modes():
    keys = (A.Keyframe(0, 0.0, "bezier"),
            A.Keyframe(10, 10.0, "bezier",
                       {"in": {"mode": "manual", "s": 0.5, "w": 0.4},
                        "out": {"mode": "manual", "s": -0.5, "w": 0.4}}),
            A.Keyframe(20, 10.0, "hold"))
    assert A.resolve_tangent(keys, 1, "in") == (0.5, 0.4)
    assert A.resolve_tangent(keys, 1, "out") == (-0.5, 0.4)
    # defaults: absent side → auto (Fritsch–Carlson)
    s_auto, w_auto = A.resolve_tangent(keys, 0, "out")
    assert w_auto == A.DERIVED_WEIGHT
    _approx(s_auto, 1.0)  # boundary key → adjacent secant
    # linear mode → adjacent secant, derived weight
    ks = (A.Keyframe(0, 0.0, "bezier", {"out": {"mode": "linear"}}),
          A.Keyframe(10, 10.0, "hold"))
    assert A.resolve_tangent(ks, 0, "out") == (1.0, A.DERIVED_WEIGHT)
    # flat → zero slope
    assert A.resolve_tangent(
        (A.Keyframe(0, 0.0, "bezier", {"out": {"mode": "flat"}}),
         A.Keyframe(10, 10.0, "hold")), 0, "out") == (0.0,
                                                     A.DERIVED_WEIGHT)


def test_auto_tangent_fritsch_carlson():
    # interior extremum → zero slope (monotonicity preserved)
    keys = (A.Keyframe(0, 0.0, "bezier"), A.Keyframe(10, 10.0, "bezier"),
            A.Keyframe(20, 0.0, "hold"))
    s, _ = A.resolve_tangent(keys, 1, "in")
    assert s == 0.0
    s, _ = A.resolve_tangent(keys, 1, "out")
    assert s == 0.0
    # monotone neighbours → harmonic mean of the secants
    keys = (A.Keyframe(0, 0.0, "bezier"), A.Keyframe(10, 10.0, "bezier"),
            A.Keyframe(30, 40.0, "hold"))
    s, _ = A.resolve_tangent(keys, 1, "in")
    dl, dr, hl, hr = 1.0, 1.5, 10.0, 20.0
    _approx(s, (2 * hr + hl + hr + 2 * hl) / ((2 * hr + hl) / dl
                                            + (hr + 2 * hl) / dr))


def test_solver_deterministic_bounded():
    # fixed-iteration bisection — identical call sites produce
    # identical outputs (the conformance vectors pin cross-runtime
    # parity; this pins in-process determinism)
    ch = _chan([A.Keyframe(0, 0.0, "bezier",
                           {"out": {"mode": "manual", "s": 0.0,
                                    "w": 0.42}}),
                A.Keyframe(10, 1.0, "hold",
                           {"in": {"mode": "manual", "s": 0.1,
                                   "w": 0.0}})])
    a = A.evaluate(ch, 4)
    b = A.evaluate(ch, 4)
    assert a == b


# ── Contract: curve validation ───────────────────────────────────────

def test_validate_curve_dict_refusals():
    with pytest.raises(A.AnimError):
        A.check_curve_dict({"out": {"mode": "weird"}})
    with pytest.raises(A.AnimError):
        A.check_curve_dict({"out": {"mode": "manual", "s": 1.0}})  # no w
    with pytest.raises(A.AnimError):
        A.check_curve_dict({"out": {"mode": "manual", "s": 1.0,
                                    "w": 1.5}})  # w > 1
    with pytest.raises(A.AnimError):
        A.check_curve_dict({"out": {"mode": "auto", "s": 0.0}})  # derived
    with pytest.raises(A.AnimError):
        A.check_curve_dict({"mid": {"mode": "flat"}})  # unknown side
    with pytest.raises(A.AnimError):
        A.check_curve_dict({"out": {"mode": "flat", "x": 1}})  # field
    # unified must pair both sides with equal slopes
    with pytest.raises(A.AnimError):
        A.check_curve_dict({"out": {"mode": "unified", "s": 1.0,
                                    "w": 0.3}})
    with pytest.raises(A.AnimError):
        A.check_curve_dict({"in": {"mode": "unified", "s": 1.0, "w": .3},
                            "out": {"mode": "unified", "s": 2.0,
                                    "w": .3}})
    ok = A.check_curve_dict({"in": {"mode": "unified", "s": 1.0,
                                    "w": 0.3},
                             "out": {"mode": "unified", "s": 1.0,
                                     "w": 0.4}})
    assert ok["in"]["mode"] == "unified"


def test_weight_monotonicity_proof_shape():
    # w <= 1 at BOTH ends guarantees P1.x in [P0.x,P3.x] and
    # P2.x in [P0.x,P3.x] — B_x is monotonic. w = 0 or 1 are legal.
    ch = _chan([A.Keyframe(0, 0.0, "bezier",
                           {"out": {"mode": "manual", "s": 0.0,
                                    "w": 1.0}}),
                A.Keyframe(10, 10.0, "hold",
                           {"in": {"mode": "manual", "s": 0.0,
                                   "w": 1.0}})])
    for f in range(11):
        v = A.evaluate(ch, f)
        assert -1e-9 <= v <= 10.0 + 1e-9


def test_channel_refuses_bound_overshoot():
    # opacity is bounded [0,1]: a bezier segment that dips below 0 is
    # refused even though both keys are in-range.
    with pytest.raises(A.AnimError):
        _chan(param="opacity", keys=[
            A.Keyframe(0, 0.5, "bezier",
                       {"out": {"mode": "manual", "s": -2.0, "w": 0.4}}),
            A.Keyframe(10, 0.5, "hold",
                       {"in": {"mode": "manual", "s": 0.0, "w": 0.4}})])
    # the in-range variant passes
    _chan(param="opacity", keys=[
        A.Keyframe(0, 0.5, "bezier",
                   {"out": {"mode": "manual", "s": 0.0, "w": 0.4}}),
        A.Keyframe(10, 0.9, "hold",
                   {"in": {"mode": "manual", "s": 0.0, "w": 0.4}})])


def test_channel_refuses_scale_zero_crossing():
    # scale keys may carry opposite signs only through a refused
    # zero-crossing segment — a monotonic negative segment is legal.
    with pytest.raises(A.AnimError):
        _chan(param="scale_x", keys=[
            A.Keyframe(0, 1.0, "bezier",
                       {"out": {"mode": "manual", "s": -1.0, "w": 0.9}}),
            A.Keyframe(10, -1.0, "hold",
                       {"in": {"mode": "manual", "s": -1.0, "w": 0.9}})])
    # entirely negative is sign-consistent — legal
    _chan(param="scale_x", keys=[
        A.Keyframe(0, -1.0, "bezier", {"out": {"mode": "flat"}}),
        A.Keyframe(10, -2.0, "hold", {"in": {"mode": "flat"}})])


def test_channel_refuses_bezier_touching_zero():
    with pytest.raises(A.AnimError):
        _chan(param="scale_y", keys=[
            A.Keyframe(0, 1.0, "bezier",
                       {"out": {"mode": "manual", "s": -0.5, "w": 0.5}}),
            A.Keyframe(4, 0.0, "hold",
                       {"in": {"mode": "manual", "s": -0.5, "w": 0.5}})])


def test_easing_registry_resolves():
    for name in A.EASINGS:
        out_sd, in_sd = A.easing_tangents(name, 0.0, 1.0, 24)
        for sd in (out_sd, in_sd):
            assert sd["mode"] == "manual"
            assert 0.0 <= sd["w"] <= 1.0
    with pytest.raises(A.AnimError):
        A.easing_tangents("nonexistent", 0.0, 1.0, 24)


def test_derived_tangent_report():
    keys = (A.Keyframe(0, 0.0, "bezier"),
            A.Keyframe(10, 10.0, "bezier",
                       {"out": {"mode": "manual", "s": 0.5, "w": 0.4}}),
            A.Keyframe(20, 10.0, "hold"))
    rep = A.derived_tangent_report(keys, 1)
    by_side = {r["side"]: r for r in rep}
    assert by_side["in"]["mode"] == "auto"
    assert by_side["out"]["mode"] == "manual"
    assert by_side["out"]["s"] == 0.5


# ── Lifecycle (WP-G): curve segments preserved, no boundary keys ─────

def test_lifecycle_bezier_no_boundary_keys():
    ch = _chan([A.Keyframe(0, 0.0, "bezier", {"out": {"mode": "flat"}}),
                A.Keyframe(10, 10.0, "hold", {"in": {"mode": "flat"}})])
    out = A.trim_channel(ch, 3, 7)
    assert [k.frame for k in out.keys] == [0, 10]
    # evaluation is identical inside the retained interval
    for f in (3, 4, 5, 6, 7):
        assert A.evaluate(out, f) == A.evaluate(ch, f)
    left, right = A.split_channel(ch, 5)
    assert [k.frame for k in left.keys] == [0, 10]
    assert [k.frame for k in right.keys] == [0, 10]
    # a hold segment still gets its boundary key (regression guard)
    hc = _chan([A.Keyframe(0, 0.0, "hold"), A.Keyframe(10, 10.0, "hold")])
    assert [k.frame for k in A.split_channel(hc, 5)[0].keys] == [0, 5, 10]


def test_move_and_duplicate_preserve_curve():
    curve = {"out": {"mode": "manual", "s": 0.5, "w": 0.4}}
    ch = _chan([A.Keyframe(0, 0.0, "bezier", curve),
                A.Keyframe(10, 1.0, "hold")])
    assert A.move_channel(ch).keys[0].curve == curve
    assert A.duplicate_channel(ch).keys[0].curve == curve


# ── Store ops (WP-E): staging, validation, linkage, reporting ────────

def _tl_and_clip(client, pid):
    tid = _tl(client, pid)["id"]
    cid = _clip(client, pid, tid)
    _seed(client, cid)
    _embed(client, pid, tid, cid)
    return tid, cid


def test_anim_curve_op_sets_tangents(client):
    pid = make_project(client)["id"]
    tid, cid = _tl_and_clip(client, pid)
    k1 = next(c for c in _channels(client, pid, tid, cid) if c["param"] == "pos_x")["keys"][1]
    _commit(client, pid, "timeline.anim.curve",
                {"timeline_id": tid, "clip_id": cid, "param": "pos_x",
                 "key_id": k1["id"],
                 "in": {"mode": "manual", "s": 0.5, "w": 0.4},
                 "out": {"mode": "flat"}})
    key = next(k for k in next(c for c in _channels(client, pid, tid, cid) if c["param"] == "pos_x")
               ["keys"] if k["id"] == k1["id"])
    assert key["curve"]["in"] == {"mode": "manual", "s": 0.5, "w": 0.4}
    assert key["curve"]["out"] == {"mode": "flat"}


def test_anim_curve_unified_linkage(client):
    pid = make_project(client)["id"]
    tid, cid = _tl_and_clip(client, pid)
    k1 = next(c for c in _channels(client, pid, tid, cid) if c["param"] == "pos_x")["keys"][1]
    # in+out side edits are one action; link is its own call
    _commit(client, pid, "timeline.anim.curve",
            {"timeline_id": tid, "clip_id": cid, "param": "pos_x",
             "key_id": k1["id"],
             "in": {"mode": "manual", "s": 0.5, "w": 0.3},
             "out": {"mode": "manual", "s": 0.5, "w": 0.7}})
    _commit(client, pid, "timeline.anim.curve",
            {"timeline_id": tid, "clip_id": cid, "param": "pos_x",
             "key_id": k1["id"], "link": True})
    key = next(k for k in next(c for c in _channels(client, pid, tid, cid) if c["param"] == "pos_x")
               ["keys"] if k["id"] == k1["id"])
    assert key["curve"]["in"]["mode"] == "unified"
    assert key["curve"]["out"]["mode"] == "unified"
    assert key["curve"]["in"]["s"] == key["curve"]["out"]["s"]
    # editing one linked side (mode omitted → stays unified)
    # propagates its slope to the unified partner
    _commit(client, pid, "timeline.anim.curve",
            {"timeline_id": tid, "clip_id": cid, "param": "pos_x",
             "key_id": k1["id"],
             "in": {"s": 2.0, "w": 0.3}})
    key = next(k for k in next(c for c in _channels(client, pid, tid, cid) if c["param"] == "pos_x")
               ["keys"] if k["id"] == k1["id"])
    assert key["curve"]["out"]["s"] == 2.0


def test_anim_curve_easing_and_reset(client):
    pid = make_project(client)["id"]
    tid, cid = _tl_and_clip(client, pid)
    k0 = next(c for c in _channels(client, pid, tid, cid) if c["param"] == "pos_x")["keys"][0]
    _commit(client, pid, "timeline.anim.curve",
            {"timeline_id": tid, "clip_id": cid, "param": "pos_x",
             "key_id": k0["id"], "easing": "ease_in_out"})
    keys = next(c for c in _channels(client, pid, tid, cid) if c["param"] == "pos_x")["keys"]
    # easing resolves BOTH segment endpoints to concrete manual tangents
    assert keys[0]["curve"]["out"]["mode"] == "manual"
    assert keys[1]["curve"]["in"]["mode"] == "manual"
    _commit(client, pid, "timeline.anim.curve",
            {"timeline_id": tid, "clip_id": cid, "param": "pos_x",
             "key_id": k0["id"], "reset": True})
    assert next(c for c in _channels(client, pid, tid, cid) if c["param"] == "pos_x")["keys"][0].get(
        "curve") in (None, {})


def test_anim_curve_preview_surfaces_refusal(client):
    pid = make_project(client)["id"]
    tid = _tl(client, pid)["id"]
    cid = _clip(client, pid, tid)
    _set_anim(client, cid, {"channels": [
        {"id": "ch-op", "param": "opacity", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "o0", "frame": 0, "value": 0.5,
                   "interp": "bezier"},
                  {"id": "o1", "frame": 24, "value": 0.5,
                   "interp": "hold"}]},
    ]})
    _embed(client, pid, tid, cid)
    # a tangent that pushes the opacity segment below 0 refuses at
    # preview — the governed surface reports the real refusal
    _preview(client, pid, "timeline.anim.curve",
             {"timeline_id": tid, "clip_id": cid, "param": "opacity",
              "key_id": "o0",
              "out": {"mode": "manual", "s": -2.0, "w": 0.4}},
             expect=422)


def test_anim_set_accepts_curve(client):
    pid = make_project(client)["id"]
    tid, cid = _tl_and_clip(client, pid)
    _commit(client, pid, "timeline.anim.set",
            {"timeline_id": tid, "clip_id": cid, "param": "pos_x",
             "frame": 60, "frame_domain": "clip_local", "value": 5.0,
             "interp": "bezier",
             "curve": {"in": {"mode": "flat"}, "out": {"mode": "flat"}}})
    key = next(k for k in next(c for c in _channels(client, pid, tid, cid) if c["param"] == "pos_x")
               ["keys"] if k["frame"] == 60)
    assert key["interp"] == "bezier"
    assert key["curve"]["in"]["mode"] == "flat"


def test_anim_curve_missing_key_refuses(client):
    pid = make_project(client)["id"]
    tid, cid = _tl_and_clip(client, pid)
    _preview(client, pid, "timeline.anim.curve",
             {"timeline_id": tid, "clip_id": cid, "param": "pos_x",
              "key_id": "nope", "out": {"mode": "flat"}}, expect=422)


# ── Render admission (WP-I): fail-closed on committed bezier ─────────

def test_render_admission_refuses_bezier():
    clip = {"clip_id": "c1", "start_frame": 0, "occ_end_frame": 10,
            "in_frame": 0, "src_fps_num": 24, "src_fps_den": 1,
            "animation": {"channels": [
                {"id": "cx", "param": "pos_x",
                 "time_domain": "clip_local", "enabled": True,
                 "static_value": None, "origin_tl_frames": 0,
                 "keys": [{"frame": 0, "value": 0.0,
                           "interp": "bezier"},
                          {"frame": 10, "value": 10.0,
                           "interp": "hold"}]}]}}
    from fractions import Fraction
    with pytest.raises(ValueError):
        anim_render.check_clip_renderable(clip, Fraction(24, 1))
    # disabled channel — inert, admitted
    clip["animation"]["channels"][0]["enabled"] = False
    anim_render.check_clip_renderable(clip, Fraction(24, 1))
    # linear — admitted
    clip["animation"]["channels"][0]["enabled"] = True
    clip["animation"]["channels"][0]["keys"][0]["interp"] = "linear"
    anim_render.check_clip_renderable(clip, Fraction(24, 1))
