"""AVEP-2-I3 — governed advanced keyframe operation tests.

Covers the authorized I3 packages: the shared ``anim.transform``
planner and its six families — temporal scaling (A), keyframe
reversal (B), staggering (C), distribution (D), ripple (E) and the
versioned clipboard paste (F) — plus the §6 simultaneous-arrangement,
atomicity, tangent and domain-safety invariants.

Every operation goes through the real UCC path — preview (identical
planner) → commit → committed-state assertion — over clips authored
via the existing lifecycle commands; the internal
``set_clip_animation`` service seeds fixtures only.
"""
import pytest

from tests.conftest import make_project
from tests.test_avep1_i2_animation import _set_anim
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _detail, _insert, _tl, _video

# ---------- helpers ----------

def _clip(client, pid, tid, sha="a0" * 32, name="clip.mp4", fps=24.0):
    _insert(client, pid, tid, _video(client, pid, name, sha=sha,
                                     fps=fps))
    return _detail(client, pid, tid)["clips"][-1]["id"]


def _seed_keys(client, cid, keys, param="pos_x", tag="",
               domain="clip_local", ch_id=None):
    _set_anim(client, cid, {"channels": [
        {"id": ch_id or f"ch-{param}{tag}", "param": param,
         "time_domain": domain, "enabled": True,
         "origin_tl_frames": 0, "keys": keys}]})


def _channels(client, pid, tid, cid):
    clip = next(c for c in _detail(client, pid, tid)["clips"]
                if c["id"] == cid)
    return clip["animation"]["channels"]


def _chan(channels, param):
    return next((c for c in channels if c["param"] == param), None)


def _xform(client, pid, tid, cid, family, expect=200, **fields):
    return _commit(client, pid, "timeline.anim.transform",
                   {"timeline_id": tid, "clip_id": cid,
                    "family": family, **fields}, expect=expect)


def _xprev(client, pid, tid, cid, family, expect=200, **fields):
    return _preview(client, pid, "timeline.anim.transform",
                    {"timeline_id": tid, "clip_id": cid,
                     "family": family, **fields}, expect=expect)


def _k(ch, frame):
    return next(k for k in ch["keys"] if k["frame"] == frame)


def _kid(ch, frame):
    return _k(ch, frame)["id"]


def _target(ch, frames):
    return {"param": ch["param"], "channel_id": ch["id"],
            "key_ids": [_kid(ch, f) for f in frames]}


def _bezier_seed(client, cid, tag=""):
    """Two-segment bezier channel with asymmetric manual tangents —
    the authored-curve fixture. Middle key carries a unified pair."""
    _seed_keys(client, cid, [
        {"id": "b0", "frame": 0, "value": 0.0, "interp": "bezier",
         "curve": {"out": {"mode": "manual", "s": 1.0, "w": 0.3}}},
        {"id": "b1", "frame": 24, "value": 24.0, "interp": "bezier",
         "curve": {"in": {"mode": "unified", "s": 0.5, "w": 0.25},
                   "out": {"mode": "unified", "s": 0.5, "w": 0.25}}},
        {"id": "b2", "frame": 48, "value": 48.0, "interp": "linear",
         "curve": {"in": {"mode": "manual", "s": 2.0, "w": 0.4}}},
    ], tag=tag)


# ---------- envelope + contract ----------

def test_transform_command_recognized_and_family_validated(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 24, "value": 24.0}])
    r = _xprev(client, pid, t["id"], cid, "scale",
               targets=[{"param": "pos_x", "key_ids": ["k0", "k1"]}],
               factor=2)
    anim = r["resolved_anim"]
    assert anim["operations"][0]["family"] == "scale"
    assert anim["clips"] == [cid]
    _xprev(client, pid, t["id"], cid, "bogus",
           targets=[{"param": "pos_x", "key_ids": ["k0"]}],
           expect=422)
    _xprev(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x", "key_ids": ["k0"]}],
           factor=2, bogus_field=1, expect=422)


def test_target_channel_and_key_identity_required(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 24, "value": 24.0}])
    _xprev(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x", "key_ids": ["missing"]}],
           factor=2, expect=422)
    _xprev(client, pid, t["id"], cid, "scale",
           targets=[{"param": "opacity", "key_ids": ["k0"]}],
           factor=2, expect=422)
    _xprev(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x", "key_ids": ["k0", "k0"]}],
           factor=2, expect=422)


# ---------- A: temporal scaling ----------

def test_scale_exact_first_pivot(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0, "interp": "linear"},
        {"id": "k1", "frame": 24, "value": 24.0, "interp": "linear"},
        {"id": "k2", "frame": 48, "value": 0.0, "interp": "linear"}])
    _xform(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x",
                     "key_ids": ["k0", "k1", "k2"]}],
           factor=2, pivot={"kind": "first"})
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 48, 96]
    assert [k["value"] for k in ch["keys"]] == [0.0, 24.0, 0.0]
    assert [k["id"] for k in ch["keys"]] == ["k0", "k1", "k2"]


def test_scale_pivot_last_and_frame(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 24, "value": 24.0},
        {"id": "k2", "frame": 48, "value": 48.0}])
    _xform(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x",
                     "key_ids": ["k0", "k1", "k2"]}],
           factor=0.5, pivot={"kind": "last"})
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [24, 36, 48]
    # explicit pivot frame (displayed clip-local coordinate)
    _xform(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x",
                     "key_ids": ["k0", "k1", "k2"]}],
           factor=2, pivot={"kind": "frame", "frame": 24})
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [24, 48, 72]


def test_scale_center_pivot(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 24, "value": 24.0},
        {"id": "k2", "frame": 48, "value": 48.0}])
    _xform(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x",
                     "key_ids": ["k0", "k1", "k2"]}],
           factor=0.5, pivot={"kind": "center"})
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    # centre = 24: 0→12, 24→24, 48→36
    assert [k["frame"] for k in ch["keys"]] == [12, 24, 36]


def test_scale_factor_refusals(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 24, "value": 24.0}])
    tgt = [{"param": "pos_x", "key_ids": ["k0", "k1"]}]
    for bad in (0, -2, "fast", None):
        _xprev(client, pid, t["id"], cid, "scale", targets=tgt,
               factor=bad, expect=422)


def test_scale_nonintegral_exact_refusal_then_reviewed_round(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 10, "value": 10.0},
        {"id": "k2", "frame": 25, "value": 25.0}])
    tgt = [{"param": "pos_x", "key_ids": ["k0", "k1", "k2"]}]
    # 0.5 × 25 = 12.5 — exact integer placement impossible
    r = _xprev(client, pid, t["id"], cid, "scale", targets=tgt,
               factor=0.5, expect=422)
    assert "non-integral" in r.json()["detail"]
    r = _xform(client, pid, t["id"], cid, "scale", targets=tgt,
               factor=0.5, rounding="round")
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 5, 13]


def test_scale_collision_refusal_and_disclosed_replace(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 12, "value": 12.0},
        {"id": "k2", "frame": 24, "value": 24.0},
        {"id": "k3", "frame": 48, "value": 48.0}])
    # scale {k1,k2} by 3 around k1 → k2 lands on 48 (k3's frame)
    _xprev(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x", "key_ids": ["k1", "k2"]}],
           factor=3, pivot={"kind": "first"}, expect=422)
    _xform(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x", "key_ids": ["k1", "k2"]}],
           factor=3, pivot={"kind": "first"}, replace=True)
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["id"] for k in ch["keys"]] == ["k0", "k1", "k2"]


def test_scale_manual_tangent_slope_and_weight(client):
    """Manual out-tangent on k0: exact affine k=2 → s' = s/2, w kept."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0, "interp": "bezier",
         "curve": {"out": {"mode": "manual", "s": 4.0, "w": 0.3}}},
        {"id": "k1", "frame": 24, "value": 24.0,
         "curve": {"in": {"mode": "manual", "s": 4.0, "w": 0.6}}}])
    _xform(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x", "key_ids": ["k0", "k1"]}],
           factor=2, pivot={"kind": "first"})
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 48]
    out = ch["keys"][0]["curve"]["out"]
    ins = ch["keys"][1]["curve"]["in"]
    assert out == {"mode": "manual", "s": 2.0, "w": 0.3}
    assert ins == {"mode": "manual", "s": 2.0, "w": 0.6}


def test_scale_unified_divergence_bakes_manual(client):
    """Unified pair whose two sides scale differently is baked to
    manual per-side (disclosed), never left unequal-unified."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "u0", "frame": 0, "value": 0.0, "interp": "bezier"},
        {"id": "u1", "frame": 10, "value": 10.0, "interp": "bezier",
         "curve": {"in": {"mode": "unified", "s": 1.0, "w": 0.3},
                   "out": {"mode": "unified", "s": 1.0, "w": 0.3}}},
        {"id": "u2", "frame": 20, "value": 20.0}])
    # scale {u1,u2} pivot first → u1 stays 10, u2 10→30: u1's in-seg
    # unchanged (ratio 1), u1's out-seg 10→20 (ratio 2) → diverged.
    _xform(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x", "key_ids": ["u1", "u2"]}],
           factor=2, pivot={"kind": "first"})
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    u1 = _k(ch, 10)
    assert u1["curve"]["in"]["mode"] == "manual"
    assert u1["curve"]["out"]["mode"] == "manual"
    assert u1["curve"]["in"]["s"] == pytest.approx(1.0)
    assert u1["curve"]["out"]["s"] == pytest.approx(0.5)
    assert u1["curve"]["in"]["w"] == 0.3


def test_scale_crossed_time_handles_preserved(client):
    """Crossed internal bezier controls (w_in+w_out>1) stay valid —
    the per-side w∈[0,1] contract is affine-stable, no erroneous
    combined-weight restriction is added."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "c0", "frame": 0, "value": 0.0, "interp": "bezier",
         "curve": {"out": {"mode": "manual", "s": 0.5, "w": 0.9}}},
        {"id": "c1", "frame": 24, "value": 24.0,
         "curve": {"in": {"mode": "manual", "s": 0.5, "w": 0.9}}}])
    _xform(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x", "key_ids": ["c0", "c1"]}],
           factor=2, pivot={"kind": "first"})
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 48]
    assert ch["keys"][0]["curve"]["out"]["w"] == 0.9
    assert ch["keys"][1]["curve"]["in"]["w"] == 0.9


# ---------- B: keyframe reversal ----------

def test_reverse_linear_values_and_interp(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0, "interp": "linear"},
        {"id": "k1", "frame": 10, "value": 10.0, "interp": "linear"},
        {"id": "k2", "frame": 40, "value": 40.0,
         "interp": "ease_in_out"}])
    r = _xprev(client, pid, t["id"], cid, "reverse",
               targets=[{"param": "pos_x",
                         "key_ids": ["k0", "k1", "k2"]}])
    op = r["resolved_anim"]["operations"][0]
    assert op["family"] == "reverse" \
        and op["targets"][0]["moved_keys"] == 3
    _xform(client, pid, t["id"], cid, "reverse",
           targets=[{"param": "pos_x",
                     "key_ids": ["k0", "k1", "k2"]}])
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    # centre = 0+40: k2 lands at 0, k1 at 30, k0 at 40 — values ride
    # the key identity.
    assert [(k["id"], k["frame"], k["value"])
            for k in ch["keys"]] == [
        ("k2", 0, 40.0), ("k1", 30, 10.0), ("k0", 40, 0.0)]
    # segment K1→K2 (linear) now leaves the reversed K2 at 0; segment
    # K0→K1 (linear) leaves the reversed K1 at 30; the right-boundary
    # image of K0 inherits K2's ease_in_out — the boundary segment
    # previously left K2.
    assert [k["interp"] for k in ch["keys"]] == [
        "linear", "linear", "ease_in_out"]


def test_reverse_round_trip_restores_exactly(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _bezier_seed(client, cid)
    tgt = [{"param": "pos_x", "key_ids": ["b0", "b1", "b2"]}]
    _xform(client, pid, t["id"], cid, "reverse", targets=tgt)
    _xform(client, pid, t["id"], cid, "reverse",
           targets=[{"param": "pos_x",
                     "key_ids": ["b0", "b1", "b2"]}])
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [(k["id"], k["frame"], k["value"], k["interp"])
            for k in ch["keys"]] == [
        ("b0", 0, 0.0, "bezier"), ("b1", 24, 24.0, "bezier"),
        ("b2", 48, 48.0, "linear")]
    b0 = _k(ch, 0)["curve"]["out"]
    b1 = _k(ch, 24)["curve"]
    b2 = _k(ch, 48)["curve"]["in"]
    assert b0 == {"mode": "manual", "s": 1.0, "w": 0.3}
    assert b1["in"]["mode"] == "unified" \
        and b1["in"]["s"] == pytest.approx(0.5)
    assert b1["out"]["mode"] == "unified" \
        and b1["out"]["s"] == pytest.approx(0.5)
    assert b2 == {"mode": "manual", "s": 2.0, "w": 0.4}


def test_reverse_exchanges_sides_and_negates_slopes(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "a", "frame": 0, "value": 0.0, "interp": "bezier",
         "curve": {"out": {"mode": "manual", "s": 1.5, "w": 0.3}}},
        {"id": "b", "frame": 24, "value": 24.0,
         "curve": {"in": {"mode": "manual", "s": 0.5, "w": 0.2}}}])
    _xform(client, pid, t["id"], cid, "reverse",
           targets=[{"param": "pos_x", "key_ids": ["a", "b"]}])
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    a, b = _k(ch, 24), _k(ch, 0)   # a ↔ b swapped positions
    # b's in-side (s=0.5,w=0.2) became its out-side negated after the
    # swap; a's out-side became a's in-side negated.
    assert b["curve"]["out"] == {"mode": "manual", "s": -0.5,
                                 "w": 0.2}
    assert a["curve"]["in"] == {"mode": "manual", "s": -1.5,
                                "w": 0.3}
    assert b["interp"] == "bezier"


def test_reverse_hold_segment_refused_not_approximated(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "h0", "frame": 0, "value": 0.0, "interp": "hold"},
        {"id": "h1", "frame": 24, "value": 24.0, "interp": "linear"},
        {"id": "h2", "frame": 48, "value": 48.0, "interp": "linear"}])
    r = _xprev(client, pid, t["id"], cid, "reverse",
               targets=[{"param": "pos_x",
                         "key_ids": ["h0", "h1", "h2"]}], expect=422)
    assert "hold" in r.json()["detail"]
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 24, 48]


def test_reverse_noncontiguous_selection_refused(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 10, "value": 10.0},
        {"id": "k2", "frame": 20, "value": 20.0},
        {"id": "k3", "frame": 30, "value": 30.0}])
    r = _xprev(client, pid, t["id"], cid, "reverse",
               targets=[{"param": "pos_x", "key_ids": ["k0", "k2"]}],
               expect=422)
    assert "contiguous" in r.json()["detail"]


# ---------- C: staggering ----------

def test_stagger_channels_deterministic_offsets(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set_anim(client, cid, {"channels": [
        {"id": "ch-x", "param": "pos_x", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "x0", "frame": 0, "value": 0.0},
                  {"id": "x1", "frame": 12, "value": 12.0}]},
        {"id": "ch-y", "param": "pos_y", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "y0", "frame": 0, "value": 0.0},
                  {"id": "y1", "frame": 12, "value": 12.0}]},
        {"id": "ch-o", "param": "opacity", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "o0", "frame": 0, "value": 1.0},
                  {"id": "o1", "frame": 12, "value": 0.5}]}]})
    _xform(client, pid, t["id"], cid, "stagger",
           targets=[
               {"channel_id": "ch-x", "key_ids": ["x0", "x1"]},
               {"channel_id": "ch-y", "key_ids": ["y0", "y1"]},
               {"channel_id": "ch-o", "key_ids": ["o0", "o1"]}],
           interval=4)
    chs = _channels(client, pid, t["id"], cid)
    assert [k["frame"] for k in _chan(chs, "pos_x")["keys"]] == [0, 12]
    assert [k["frame"] for k in _chan(chs, "pos_y")["keys"]] == [4, 16]
    assert [k["frame"] for k in _chan(chs, "opacity")["keys"]] == [8, 20]


def test_stagger_backward_start_and_groups(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set_anim(client, cid, {"channels": [
        {"id": "ch-x", "param": "pos_x", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "x0", "frame": 20, "value": 0.0}]},
        {"id": "ch-y", "param": "pos_y", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "y0", "frame": 20, "value": 0.0}]}]})
    # backward direction: earlier keys for later groups
    _xform(client, pid, t["id"], cid, "stagger",
           targets=[
               {"channel_id": "ch-x", "key_ids": ["x0"], "group": 0},
               {"channel_id": "ch-y", "key_ids": ["y0"], "group": 1}],
           interval=5, direction="backward", start=2)
    chs = _channels(client, pid, t["id"], cid)
    assert [k["frame"] for k in _chan(chs, "pos_x")["keys"]] == [18]
    assert [k["frame"] for k in _chan(chs, "pos_y")["keys"]] == [13]


def test_stagger_collision_refusal(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 4, "value": 4.0}])
    _xprev(client, pid, t["id"], cid, "stagger",
           targets=[{"param": "pos_x", "key_ids": ["k0"],
                     "group": 1}],
           interval=4, expect=422)  # k0 → 4 collides with k1


# ---------- D: distribution ----------

def test_distribute_even_integer_allocation(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "d0", "frame": 0, "value": 0.0},
        {"id": "d1", "frame": 3, "value": 10.0},
        {"id": "d2", "frame": 5, "value": 20.0},
        {"id": "d3", "frame": 7, "value": 30.0},
        {"id": "d4", "frame": 16, "value": 40.0}])
    _xform(client, pid, t["id"], cid, "distribute",
           targets=[{"param": "pos_x",
                     "key_ids": ["d0", "d1", "d2", "d3", "d4"]}])
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    # endpoints fixed; interior evenly placed at 4-frame intervals
    assert [(k["id"], k["frame"]) for k in ch["keys"]] == [
        ("d0", 0), ("d1", 4), ("d2", 8), ("d3", 12), ("d4", 16)]
    assert [k["value"] for k in ch["keys"]] == [
        0.0, 10.0, 20.0, 30.0, 40.0]


def test_distribute_unresolved_collision_refused(client):
    """An evenly distributed position landing on an unselected key is
    refused (default collision policy) — then disclosed and displaced
    under explicit replace."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "d0", "frame": 0, "value": 0.0},
        {"id": "d1", "frame": 4, "value": 4.0},
        {"id": "d2", "frame": 5, "value": 5.0},
        {"id": "d3", "frame": 10, "value": 10.0}])
    # distribute {d0,d1,d3} → 0,5,10: frame 5 collides with d2
    _xprev(client, pid, t["id"], cid, "distribute",
           targets=[{"param": "pos_x",
                     "key_ids": ["d0", "d1", "d3"]}], expect=422)
    _xform(client, pid, t["id"], cid, "distribute",
           targets=[{"param": "pos_x",
                     "key_ids": ["d0", "d1", "d3"]}], replace=True)
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [(k["id"], k["frame"]) for k in ch["keys"]] == [
        ("d0", 0), ("d1", 5), ("d3", 10)]


def test_distribute_manual_slope_rescaled_by_actual_ratio(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "d0", "frame": 0, "value": 0.0, "interp": "bezier",
         "curve": {"out": {"mode": "manual", "s": 3.0, "w": 0.4}}},
        {"id": "d1", "frame": 10, "value": 10.0},
        {"id": "d2", "frame": 40, "value": 40.0}])
    # distribute {d0,d1,d2}: endpoints fixed, d1 → 20 (span 10→20)
    _xform(client, pid, t["id"], cid, "distribute",
           targets=[{"param": "pos_x",
                     "key_ids": ["d0", "d1", "d2"]}])
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 20, 40]
    # d0's out-segment doubled 10→20 frames: slope halves.
    assert ch["keys"][0]["curve"]["out"] == {
        "mode": "manual", "s": 1.5, "w": 0.4}


# ---------- E: ripple ----------

def test_ripple_subsequent_scope_and_retained(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 12, "value": 12.0},
        {"id": "k2", "frame": 24, "value": 24.0},
        {"id": "k3", "frame": 36, "value": 36.0}])
    _xform(client, pid, t["id"], cid, "ripple",
           targets=[{"param": "pos_x", "key_ids": ["k1"]}],
           delta=8)
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    # k1 selected + everything after it ripples; k0 retained
    assert [(k["id"], k["frame"]) for k in ch["keys"]] == [
        ("k0", 0), ("k1", 20), ("k2", 32), ("k3", 44)]


def test_ripple_selected_only(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 12, "value": 12.0},
        {"id": "k2", "frame": 24, "value": 24.0}])
    _xform(client, pid, t["id"], cid, "ripple",
           targets=[{"param": "pos_x", "key_ids": ["k1"]}],
           delta=-4, include_subsequent=False)
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [(k["id"], k["frame"]) for k in ch["keys"]] == [
        ("k0", 0), ("k1", 8), ("k2", 24)]


def test_ripple_negative_refused_and_zero_delta(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 4, "value": 0.0},
        {"id": "k1", "frame": 12, "value": 12.0}])
    _xprev(client, pid, t["id"], cid, "ripple",
           targets=[{"param": "pos_x", "key_ids": ["k0", "k1"]}],
           delta=-8, expect=422)
    _xprev(client, pid, t["id"], cid, "ripple",
           targets=[{"param": "pos_x", "key_ids": ["k0"]}],
           delta=0, expect=422)


def test_ripple_never_touches_other_clips(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"], sha="a0" * 32, name="c1.mp4")
    cid2 = _clip(client, pid, t["id"], sha="b0" * 32, name="c2.mp4")
    _seed_keys(client, cid, [{"id": "k0", "frame": 4, "value": 0.0}])
    _seed_keys(client, cid2, [{"id": "q0", "frame": 4, "value": 0.0}],
               tag="2")
    _xform(client, pid, t["id"], cid, "ripple",
           targets=[{"param": "pos_x", "key_ids": ["k0"]}],
           delta=10)
    ch2 = _chan(_channels(client, pid, t["id"], cid2), "pos_x")
    assert [k["frame"] for k in ch2["keys"]] == [4]


# ---------- F: copy / paste ----------

_CLIP24 = {"version": 1, "channels": [
    {"param": "pos_x", "time_domain": "clip_local",
     "fps_num": 24, "fps_den": 1,
     "keys": [{"dt": 0, "value": 0.0, "interp": "linear"},
              {"dt": 8, "value": 8.0, "interp": "bezier",
               "curve": {"out": {"mode": "manual", "s": 1.0,
                                 "w": 0.3}}},
              {"dt": 16, "value": 0.0, "interp": "linear"}]}]}


def test_paste_at_frame_fresh_identities(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _xform(client, pid, t["id"], cid, "paste",
           data=_CLIP24, at_frame=10)
    eff = next(e for e in _channels(client, pid, t["id"], cid)
               if e["param"] == "pos_x")
    assert [k["frame"] for k in eff["keys"]] == [10, 18, 26]
    assert all(k["id"] for k in eff["keys"])
    # clipboard carries no ids — pasted ids are fresh generated
    assert len({k["id"] for k in eff["keys"]}) == 3
    assert eff["keys"][1]["curve"]["out"] == {
        "mode": "manual", "s": 1.0, "w": 0.3}


def test_paste_collision_refusal_and_replace(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [{"id": "old", "frame": 18,
                              "value": 99.0}])
    _xprev(client, pid, t["id"], cid, "paste",
           data=_CLIP24, at_frame=10, expect=422)
    _xform(client, pid, t["id"], cid, "paste",
           data=_CLIP24, at_frame=10, replace=True)
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [10, 18, 26]
    assert all(k["id"] != "old" for k in ch["keys"])


def test_paste_domain_and_fps_conversion(client):
    """clip_local@30 clipboard into a source_content channel on a
    24fps clip: dt maps through the explicit rate 24/30."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)  # 24fps timeline
    cid = _clip(client, pid, t["id"], fps=24.0)
    _seed_keys(client, cid, [{"id": "s0", "frame": 30, "value": 0.0}],
               domain="source_content")
    _xform(client, pid, t["id"], cid, "paste",
           data={"version": 1, "channels": [
               {"param": "pos_x", "time_domain": "clip_local",
                "fps_num": 30, "fps_den": 1,
                "keys": [{"dt": 0, "value": 0.0},
                         {"dt": 10, "value": 5.0}]}]},
           at_frame=0)
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    # dt 10 @30fps → 8 source frames @24fps; pasted at source 0;
    # the seeded key at 30 is untouched.
    assert [(k["frame"], k["value"]) for k in ch["keys"]] == [
        (0, 0.0), (8, 5.0), (30, 0.0)]


def test_paste_ambiguous_rate_refused_then_reviewed(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    data = {"version": 1, "channels": [
        {"param": "pos_x", "time_domain": "clip_local",
         "fps_num": 30, "fps_den": 1,
         "keys": [{"dt": 0, "value": 0.0},
                  {"dt": 7, "value": 7.0}]}]}
    # 7 × 24/30 = 5.6 — ambiguous: refused without a rounding policy
    _xprev(client, pid, t["id"], cid, "paste", data=data,
           at_frame=0, expect=422)
    _xform(client, pid, t["id"], cid, "paste", data=data,
           at_frame=0, rounding="round")
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 6]


def test_paste_contract_refusals(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _xprev(client, pid, t["id"], cid, "paste",
           data={"version": 99, "channels": _CLIP24["channels"]},
           at_frame=0, expect=422)
    _xprev(client, pid, t["id"], cid, "paste",
           data={"version": 1, "channels": [
               {"param": "pos_x", "time_domain": "normalized",
                "fps_num": 24, "fps_den": 1,
                "keys": [{"dt": 0, "value": 0.0}]}]},
           at_frame=0, expect=422)
    _xprev(client, pid, t["id"], cid, "paste",
           data={"version": 1, "channels": [
               {"param": "pos_x", "time_domain": "clip_local",
                "fps_num": 24, "fps_den": 1,
                "keys": [{"dt": 0, "value": 0.0,
                          "interp": "bounce"}]}]},
           at_frame=0, expect=422)
    _xprev(client, pid, t["id"], cid, "paste",
           data=_CLIP24, at_frame=0,
           map=[{"source_param": "pos_x", "target_param": "pos_y"}],
           expect=422)  # cross-unit mapping refused


def test_paste_creates_channel(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [{"id": "k0", "frame": 0, "value": 0.0}])
    data = {"version": 1, "channels": [
        {"param": "rotation_deg", "time_domain": "clip_local",
         "fps_num": 24, "fps_den": 1,
         "keys": [{"dt": 0, "value": 0.0},
                  {"dt": 12, "value": 90.0}]}]}
    _xform(client, pid, t["id"], cid, "paste",
           data=data, at_frame=4)
    ch = _chan(_channels(client, pid, t["id"], cid), "rotation_deg")
    assert ch is not None
    assert ch["time_domain"] == "clip_local"
    assert [k["frame"] for k in ch["keys"]] == [4, 16]


# ---------- §6: simultaneity, atomicity, safety ----------

def test_simultaneous_swap_arrangement_accepted(client):
    """Two keys exchanging positions via scale is validated on the
    FINAL arrangement — a sequential anim.move plan would refuse the
    intermediate collision."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 10, "value": 10.0},
        {"id": "k1", "frame": 20, "value": 20.0}])
    # k=−1 is refused (reversal is a separate family), but the swap
    # permutation still must pass planning: use reverse instead.
    _xform(client, pid, t["id"], cid, "reverse",
           targets=[{"param": "pos_x", "key_ids": ["k0", "k1"]}])
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [(k["id"], k["frame"]) for k in ch["keys"]] == [
        ("k1", 10), ("k0", 20)]


def test_batch_atomicity_transform_plus_bad_op(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 24, "value": 24.0}])
    _commit(client, pid, "timeline.anim.batch",
            {"timeline_id": t["id"], "operations": [
                {"op": "anim.transform", "clip_id": cid,
                 "family": "scale",
                 "targets": [{"param": "pos_x",
                              "key_ids": ["k0", "k1"]}],
                 "factor": 2, "pivot": {"kind": "first"}},
                {"op": "anim.move", "clip_id": cid,
                 "channel_id": "nope", "key_id": "k0", "frame": 1}]},
            expect=422)
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 24]  # rolled back


def test_transform_key_bound(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _xprev(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x",
                     "key_ids": [f"k{i}" for i in range(129)]}],
           factor=2, expect=422)


def test_reserved_domain_channel_refused(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [{"id": "z0", "frame": 0, "value": 0.5},
                             {"id": "z1", "frame": 24, "value": 1.0}],
               domain="composition")
    r = _xprev(client, pid, t["id"], cid, "scale",
               targets=[{"param": "pos_x", "key_ids": ["z0", "z1"]}],
               factor=2, expect=422)
    assert "reserved" in r.json()["detail"]


def _embed_anim_snapshot(client, pid, tid, cid):
    """Embed seeded anim rows into a revision snapshot via a
    geometry-preserving clip move (I3 convention) — snapshots capture
    state at command time."""
    start = next(c["start_frames"]
                 for c in _detail(client, pid, tid)["clips"]
                 if c["id"] == cid)
    _commit(client, pid, "timeline.clip.move",
            {"timeline_id": tid, "clip_id": cid,
             "start_frames": start})


def test_transform_undo_redo(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 24, "value": 24.0}])
    _embed_anim_snapshot(client, pid, t["id"], cid)
    _xform(client, pid, t["id"], cid, "scale",
           targets=[{"param": "pos_x", "key_ids": ["k0", "k1"]}],
           factor=2, pivot={"kind": "first"})
    _commit(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 24]
    _commit(client, pid, "timeline.redo", {"timeline_id": t["id"]})
    ch = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [0, 48]


def test_transform_stale_revision_refused(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _seed_keys(client, cid, [
        {"id": "k0", "frame": 0, "value": 0.0},
        {"id": "k1", "frame": 24, "value": 24.0}])
    _commit(client, pid, "timeline.anim.transform",
            {"timeline_id": t["id"], "clip_id": cid,
             "family": "scale",
             "targets": [{"param": "pos_x", "key_ids": ["k0", "k1"]}],
             "factor": 2, "pivot": {"kind": "first"},
             "expected_timeline": {"id": t["id"], "revision": 0,
                                   "clip_count": 1}},
            expect=422)


def test_scale_zero_crossing_safety_preserved(client):
    """A paste creating a bezier scale segment through zero is still
    refused by the canonical contract inside the transform planner —
    the new op adds no bypass."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    r = _xprev(client, pid, t["id"], cid, "paste",
               data={"version": 1, "channels": [
                   {"param": "scale_x", "time_domain": "clip_local",
                    "fps_num": 24, "fps_den": 1,
                    "keys": [{"dt": 0, "value": 1.0,
                              "interp": "bezier"},
                             {"dt": 24, "value": -1.0}]}]},
               at_frame=0, expect=422)
    assert "zero" in r.json()["detail"].lower() or "scale" in \
        r.json()["detail"].lower()


def test_transform_measured_workloads(client, capsys):
    """Package I — representative measured workloads, not threshold
    theatre. Actual elapsed times are printed for the report; the
    ceilings are deliberately loose catastrophe bounds only."""
    import time
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    tid = t["id"]
    results = {}

    # W1 normal: stagger across 4 channels x 12 keys (48-key fan-out)
    cid = _clip(client, pid, tid, sha="b1" * 32)
    _set_anim(client, cid, {"channels": [
        {"id": f"ch-w1-{p}", "param": p,
         "time_domain": "clip_local", "enabled": True,
         "origin_tl_frames": 0,
         "keys": [{"id": f"{p}-{f}", "frame": f,
                   "value": (0.5 if p == "opacity"
                             else float(f + i)),
                   "interp": "linear"}
                  for f in range(0, 96, 8)]}
        for i, p in enumerate(
            ["pos_x", "pos_y", "scale_x", "opacity"])]})
    chans = _channels(client, pid, tid, cid)
    targets = [{"channel_id": c["id"],
                "key_ids": [k["id"] for k in c["keys"]]}
               for c in chans]
    t0 = time.perf_counter()
    _xform(client, pid, tid, cid, "stagger",
           targets=targets, interval=4)
    results["W1 stagger 4chx12k preview+commit"] = \
        time.perf_counter() - t0

    # W2 stress: scale at the 128-key planner bound in one channel
    cid = _clip(client, pid, tid, sha="b2" * 32)
    _seed_keys(client, cid, [
        {"id": f"w2-{f}", "frame": f * 2, "value": float(f),
         "interp": "linear"} for f in range(128)])
    ch = _channels(client, pid, tid, cid)[0]
    t0 = time.perf_counter()
    _xform(client, pid, tid, cid, "scale",
           targets=[{"channel_id": ch["id"],
                     "key_ids": [k["id"] for k in ch["keys"]]}],
           factor=0.5, pivot={"kind": "first"},
           rounding="round")
    results["W2 scale 128k preview+commit"] = \
        time.perf_counter() - t0

    # W3 stress: distribute 96 keys + ripple 96 keys on one channel
    cid = _clip(client, pid, tid, sha="b3" * 32)
    _seed_keys(client, cid, [
        {"id": f"w3-{f}", "frame": f, "value": float(f % 7),
         "interp": "linear"} for f in range(0, 384, 4)],
        tag="w3")
    ch = _channels(client, pid, tid, cid)[0]
    keys = [k["id"] for k in ch["keys"]]
    t0 = time.perf_counter()
    _xform(client, pid, tid, cid, "distribute",
           targets=[{"channel_id": ch["id"],
                     "key_ids": keys[:96]}])
    results["W3 distribute 96k preview+commit"] = \
        time.perf_counter() - t0
    ch = _channels(client, pid, tid, cid)[0]
    t0 = time.perf_counter()
    _xform(client, pid, tid, cid, "ripple",
           targets=[{"channel_id": ch["id"],
                     "key_ids": [ch["keys"][0]["id"]]}],
           delta=12, include_subsequent=True)
    results["W4 ripple ~95k preview+commit"] = \
        time.perf_counter() - t0

    for name, dt in results.items():
        assert dt < 10.0, f"{name} catastrophic: {dt:.3f}s"
    with capsys.disabled():
        for name, dt in results.items():
            print(f"AVEP-2-I3-PERF {name}: {dt*1000:.1f}ms")
