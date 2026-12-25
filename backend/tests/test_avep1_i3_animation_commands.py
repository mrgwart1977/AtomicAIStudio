"""AVEP-1-I3 — governed UCC animation editing tests.

Covers the authorized I3 work packages: command vocabulary + typed
contracts (I3-A), static transform editing (I3-B), keyframe editing
(I3-C), channel enablement/reset/interpolation (I3-D), governed
preview/approval/commit/audit integration (I3-E), timeline revision +
undo/redo (I3-F), atomic batch editing (I3-G) and lifecycle
compatibility (I3-H regression obligations).

Every edit goes through the real command path — preview → commit —
over clips authored via the existing insert/trim/split lifecycle
commands. Seed animation state where a test needs a starting point is
written through the same I3 commands themselves wherever practical;
the internal ``set_clip_animation`` service is used only to seed
multi-channel fixtures identical to the I2 suite.
"""
from app.domain import anim_store
from tests.conftest import make_project
from tests.test_avep1_i2_animation import _eval, _rows, _set_anim
from tests.test_c4b_shot_generate import _commit, _preview, _rev
from tests.test_c5a_timeline import _detail, _insert, _tl, _video

# ---------- helpers ----------

def _clip(client, pid, tid, sha="a0" * 32, name="clip.mp4"):
    """Insert a 72f@24 clip on a 24fps timeline; return its clip id."""
    _insert(client, pid, tid, _video(client, pid, name, sha=sha))
    return _detail(client, pid, tid)["clips"][-1]["id"]


def _seed(client, cid, tag=""):
    """Seed the I2-style fixture: a clip_local pos_x ramp (k0/k1/k2)
    plus a static opacity channel and a source_content rotation
    channel. ``tag`` differentiates channel ids — they are globally
    unique rows, unlike channel-scoped keyframe ids."""
    _set_anim(client, cid, {"channels": [
        {"id": f"ch-pos{tag}", "param": "pos_x",
         "time_domain": "clip_local", "enabled": True,
         "origin_tl_frames": 0,
         "keys": [{"id": "k0", "frame": 0, "value": 0.0,
                   "interp": "linear"},
                  {"id": "k1", "frame": 24, "value": 24.0,
                   "interp": "linear"},
                  {"id": "k2", "frame": 48, "value": 0.0,
                   "interp": "linear"}]},
        {"id": f"ch-op{tag}", "param": "opacity",
         "time_domain": "clip_local", "enabled": True,
         "static_value": 0.75, "origin_tl_frames": 0, "keys": []},
        {"id": f"ch-rot{tag}", "param": "rotation_deg",
         "time_domain": "source_content", "enabled": True,
         "origin_tl_frames": 0,
         "keys": [{"id": "r0", "frame": 0, "value": 0.0,
                   "interp": "linear"},
                  {"id": "r1", "frame": 72, "value": 72.0,
                   "interp": "linear"}]},
    ]})


def _embed(client, pid, tid, cid):
    """Fire a geometry-preserving clip move so the newest timeline
    revision snapshot embeds the seeded anim rows — snapshots capture
    state at command time (I2 convention)."""
    start = next(c["start_frames"]
                 for c in _detail(client, pid, tid)["clips"]
                 if c["id"] == cid)
    _commit(client, pid, "timeline.clip.move",
            {"timeline_id": tid, "clip_id": cid,
             "start_frames": start})


def _anim_clip(client, pid, tid, sha="a0" * 32, name="anim.mp4",
               embed=True, tag=""):
    cid = _clip(client, pid, tid, sha=sha, name=name)
    _seed(client, cid, tag=tag)
    if embed:
        _embed(client, pid, tid, cid)
    return cid


def _channels(client, pid, tid, cid):
    clips = _detail(client, pid, tid)["clips"]
    clip = next(c for c in clips if c["id"] == cid)
    return clip["animation"]["channels"]


def _chan(channels, param):
    return next((c for c in channels if c["param"] == param), None)


def _kf(ch, frame):
    return next(k for k in ch["keys"] if k["frame"] == frame)


def _tl_rev(client, pid, tid):
    return client.get(f"/api/projects/{pid}/timelines/{tid}"
                      ).json()["revision"]


def _p(client, pid, ct, payload, expect=200):
    return _preview(client, pid, ct, payload, expect=expect)


def _c(client, pid, ct, payload, expect=200, key=None):
    return _commit(client, pid, ct, payload, expect=expect, key=key)


# ---------- I3-A: command contracts ----------

def test_all_nine_command_types_recognized(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    tid = t["id"]
    base = {"timeline_id": tid, "clip_id": cid}
    for ct, extra in (
            ("timeline.transform.set", {"values": {"pos_x": 1.0}}),
            ("timeline.transform.reset", {"params": ["pos_x"]}),
            ("timeline.anim.set",
             {"param": "pos_y", "frame": 5, "value": 2.0}),
            ("timeline.anim.delete",
             {"param": "pos_x", "key_id": "k1"}),
            ("timeline.anim.move",
             {"param": "pos_x", "key_id": "k1", "frame": 30}),
            ("timeline.anim.enable",
             {"param": "pos_x", "enabled": False}),
            ("timeline.anim.reset", {"param": "pos_x"}),
            ("timeline.anim.interp",
             {"param": "pos_x", "interp": "ease_in_out"}),
            ("timeline.anim.batch",
             {"operations": [
                 {"op": "transform.set", "clip_id": cid,
                  "values": {"pos_x": 1.0}}]})):
        pl = {**base, **extra}
        if ct == "timeline.anim.batch":
            pl.pop("clip_id")  # batch members carry their own clip_id
        r = _p(client, pid, ct, pl)
        assert r["command"]["command_type"] == ct


def test_unknown_command_and_operation_rejected(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _p(client, pid, "timeline.anim.bogus",
       {"timeline_id": t["id"], "clip_id": cid}, expect=422)
    _p(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "anim.bogus", "clip_id": cid}]}, expect=422)
    # batch is not a legal batch member — no nested batches.
    _p(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "anim.batch", "clip_id": cid}]}, expect=422)


def test_typed_payload_validation(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    base = {"timeline_id": t["id"], "clip_id": cid}
    # unknown parameter
    _p(client, pid, "timeline.transform.set",
       {**base, "values": {"bogus": 1.0}}, expect=422)
    # non-numeric value
    _p(client, pid, "timeline.transform.set",
       {**base, "values": {"pos_x": "high"}}, expect=422)
    # out-of-range opacity
    _p(client, pid, "timeline.transform.set",
       {**base, "values": {"opacity": 1.5}}, expect=422)
    _p(client, pid, "timeline.transform.set",
       {**base, "values": {"opacity": -0.1}}, expect=422)
    # unsupported interpolation (bezier is supported since AVEP-2-I1 —
    # "bogus" is the still-refused representative)
    _p(client, pid, "timeline.anim.interp",
       {**base, "param": "pos_x", "interp": "bogus"}, expect=422)
    # unsupported frame domain (reserved future domain)
    _p(client, pid, "timeline.anim.set",
       {**base, "param": "pos_x", "frame": 10, "value": 1.0,
        "frame_domain": "composition"}, expect=422)
    # unknown payload field — strict rejection
    _p(client, pid, "timeline.transform.set",
       {**base, "values": {"pos_x": 1.0}, "mystery": 1}, expect=422)
    # anim.set create requires frame + value + param
    _p(client, pid, "timeline.anim.set",
       {**base, "param": "pos_x", "frame": 10}, expect=422)
    _p(client, pid, "timeline.anim.set",
       {**base, "frame": 10, "value": 1.0}, expect=422)
    # anim ops require a channel target (param or channel_id)
    _p(client, pid, "timeline.anim.enable",
       {**base, "enabled": False}, expect=422)
    # key_id alone never resolves a channel
    _p(client, pid, "timeline.anim.delete",
       {**base, "key_id": "k1"}, expect=422)


# ---------- ownership and identity ----------

def test_channel_scoped_keyframe_identity(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    # Same textual key id in two different channels — legal, scoped.
    _set_anim(client, cid, {"channels": [
        {"id": "chA", "param": "pos_x", "keys": [
            {"id": "dup", "frame": 4, "value": 1.0, "interp": "hold"}]},
        {"id": "chB", "param": "pos_y", "keys": [
            {"id": "dup", "frame": 8, "value": 2.0, "interp": "hold"}]},
    ]})
    _c(client, pid, "timeline.anim.delete",
       {"timeline_id": t["id"], "clip_id": cid,
        "param": "pos_x", "key_id": "dup"})
    chans = _channels(client, pid, t["id"], cid)
    assert _chan(chans, "pos_x")["keys"] == []
    assert len(_chan(chans, "pos_y")["keys"]) == 1


def test_conflicting_param_and_channel_id_rejected(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _p(client, pid, "timeline.anim.enable",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "channel_id": "ch-op", "enabled": False}, expect=422)


def test_cross_timeline_and_project_rejected(client):
    pid = make_project(client)["id"]
    t1 = _tl(client, pid, "One")
    t2 = _tl(client, pid, "Two")
    cid = _anim_clip(client, pid, t1["id"])
    # clip lives on t1 — addressing it through t2 refuses
    _c(client, pid, "timeline.anim.enable",
       {"timeline_id": t2["id"], "clip_id": cid, "param": "pos_x",
        "enabled": False}, expect=404)
    # another project's timeline id refuses (project isolation)
    pid2 = make_project(client)["id"]
    _c(client, pid2, "timeline.anim.enable",
       {"timeline_id": t1["id"], "clip_id": cid, "param": "pos_x",
        "enabled": False}, expect=404)


def test_unknown_clip_and_keyframe(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.enable",
       {"timeline_id": t["id"], "clip_id": "nope", "param": "pos_x",
        "enabled": False}, expect=404)
    _c(client, pid, "timeline.anim.delete",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": "nope"}, expect=422)
    _c(client, pid, "timeline.anim.enable",
       {"timeline_id": t["id"], "clip_id": cid, "param": "scale_y",
        "enabled": False}, expect=422)  # no such channel on the clip


# ---------- I3-B: static transform editing ----------

def test_transform_set_creates_channel_and_evaluates(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _c(client, pid, "timeline.transform.set",
       {"timeline_id": t["id"], "clip_id": cid,
        "values": {"pos_x": 5.0, "scale_x": 2.0}})
    chans = _channels(client, pid, t["id"], cid)
    assert _chan(chans, "pos_x")["static_value"] == 5.0
    assert _chan(chans, "scale_x")["static_value"] == 2.0
    out = _eval(client, cid, 10)
    assert out["pos_x"] == 5.0 and out["scale_x"] == 2.0


def test_transform_set_all_eight_params(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    vals = {"pos_x": 1.0, "pos_y": -2.0, "scale_x": 1.5, "scale_y": -1.0,
            "rotation_deg": 90.0, "anchor_x": 0.0, "anchor_y": 1.0,
            "opacity": 0.5}
    _c(client, pid, "timeline.transform.set",
       {"timeline_id": t["id"], "clip_id": cid, "values": vals})
    out = _eval(client, cid, 0)
    for k, v in vals.items():
        assert out[k] == v, k
    # negative scale = reflection — accepted by the qualified contract
    assert _chan(_channels(client, pid, t["id"], cid),
                 "scale_y")["static_value"] == -1.0


def test_transform_set_preserves_keyframes_and_unrelated(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.transform.set",
       {"timeline_id": t["id"], "clip_id": cid,
        "values": {"pos_x": 7.0}})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    # static fallback changed; keyframes + identity + enabled survive
    assert pos["static_value"] == 7.0
    assert [k["id"] for k in pos["keys"]] == ["k0", "k1", "k2"]
    assert pos["id"] == "ch-pos" and pos["enabled"] is True
    # evaluated output still driven by keyframes, not the fallback
    assert _eval(client, cid, 24)["pos_x"] == 24.0
    # unrelated channel untouched
    assert _chan(_channels(client, pid, t["id"], cid),
                 "opacity")["static_value"] == 0.75


def test_transform_set_preview_static_vs_animated_note(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    r = _p(client, pid, "timeline.transform.set",
           {"timeline_id": t["id"], "clip_id": cid,
            "values": {"pos_x": 3.0, "scale_y": 1.25}})
    changes = {c["param"]: c
               for c in r["resolved_anim"]["operations"][0]["changes"]}
    assert changes["pos_x"]["static_only"] is False
    assert "fallback" in changes["pos_x"]["note"]
    assert changes["scale_y"]["static_only"] is True


def test_transform_reset_restores_neutral_selectively(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.transform.reset",
       {"timeline_id": t["id"], "clip_id": cid, "params": ["opacity"]})
    chans = _channels(client, pid, t["id"], cid)
    assert _chan(chans, "opacity")["static_value"] is None
    # evaluated value falls back to the param default
    assert _eval(client, cid, 0)["opacity"] == 1.0
    # reset on a param with no channel — benign no-op on that param
    _c(client, pid, "timeline.transform.reset",
       {"timeline_id": t["id"], "clip_id": cid,
        "params": ["scale_x"]})
    # keyframes never touched by static reset
    assert len(_chan(_channels(client, pid, t["id"], cid),
                     "pos_x")["keys"]) == 3


# ---------- I3-C: keyframe editing ----------

def test_anim_set_creates_keyframe_and_channel(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.set",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_y",
        "frame": 10, "value": 4.5, "interp": "ease_in_out"})
    chans = _channels(client, pid, t["id"], cid)
    ch = _chan(chans, "pos_y")
    assert ch is not None and ch["time_domain"] == "clip_local"
    assert len(ch["keys"]) == 1
    k = ch["keys"][0]
    # generated stable identity, correct frame/value/interp
    assert k["id"] and k["frame"] == 10
    assert k["value"] == 4.5 and k["interp"] == "ease_in_out"
    assert _eval(client, cid, 0)["pos_y"] == 4.5  # leading hold


def test_anim_set_update_preserves_identity(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.set",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": "k1", "value": 99.0, "interp": "hold"})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    k = _kf(pos, 24)
    assert k["id"] == "k1" and k["value"] == 99.0
    assert k["interp"] == "hold"
    assert _eval(client, cid, 30)["pos_x"] == 99.0


def test_anim_set_collision_rejected_then_explicit_replace(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    base = {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
            "frame": 24, "value": 1.0}
    _c(client, pid, "timeline.anim.set", base, expect=422)
    _c(client, pid, "timeline.anim.set", {**base, "replace": True})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    k = _kf(pos, 24)
    # displaced identity is identified; a NEW identity survives
    assert k["id"] != "k1" and k["value"] == 1.0
    assert [x["id"] for x in pos["keys"]] != ["k0", "k1", "k2"]
    assert len(pos["keys"]) == 3


def test_anim_delete_and_final_key(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.delete",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": "k1"})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["id"] for k in pos["keys"]] == ["k0", "k2"]
    # delete the final key — valid persistent empty-channel state
    cid2 = _clip(client, pid, t["id"], sha="b1" * 32)
    _c(client, pid, "timeline.anim.set",
       {"timeline_id": t["id"], "clip_id": cid2, "param": "pos_y",
        "frame": 0, "value": 3.0})
    ch = _chan(_channels(client, pid, t["id"], cid2), "pos_y")
    kid = ch["keys"][0]["id"]
    _c(client, pid, "timeline.anim.delete",
       {"timeline_id": t["id"], "clip_id": cid2, "param": "pos_y",
        "key_id": kid})
    ch = _chan(_channels(client, pid, t["id"], cid2), "pos_y")
    assert ch["keys"] == [] and ch["id"]
    assert _eval(client, cid2, 5)["pos_y"] == 0.0  # static fallback


def test_anim_move_reorders_and_preserves_identity(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.move",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": "k2", "frame": 12})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [(k["id"], k["frame"]) for k in pos["keys"]] == [
        ("k0", 0), ("k2", 12), ("k1", 24)]  # canonical order kept
    assert _eval(client, cid, 12)["pos_x"] == 0.0


def test_anim_move_collision_rejected_then_replace(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    base = {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
            "key_id": "k2", "frame": 24}
    _c(client, pid, "timeline.anim.move", base, expect=422)
    _c(client, pid, "timeline.anim.move", {**base, "replace": True})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [(k["id"], k["frame"]) for k in pos["keys"]] == [
        ("k0", 0), ("k2", 24)]  # k1 displaced, k2 kept its identity


def test_anim_move_with_value_update(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.move",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": "k0", "frame": 6, "value": -3.0})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    k = _kf(pos, 6)
    assert k["id"] == "k0" and k["value"] == -3.0


# ---------- time-domain + origin mapping ----------

def test_clip_local_frame_maps_through_origin(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    # Split at clip-local 36 — the right fragment's clip_local channel
    # inherits origin -36; a clip-local edit must land at stored 36.
    _c(client, pid, "timeline.clip.split",
       {"timeline_id": t["id"], "clip_id": cid, "at_frame": 36})
    clips = _detail(client, pid, t["id"])["clips"]
    right = next(c for c in clips if c["id"] != cid)
    rch = _chan(right["animation"]["channels"], "pos_x")
    assert rch["origin_tl_frames"] == -36
    # clip-local 4 on the right fragment resolves to stored frame 40
    # (4 - (-36)); clip-local 0 would collide with the split's
    # boundary key at stored 36 — that rejection is covered elsewhere.
    r = _p(client, pid, "timeline.anim.set",
           {"timeline_id": t["id"], "clip_id": right["id"],
            "param": "pos_x", "frame": 4, "value": 5.0})
    eff = r["resolved_anim"]["operations"][0]
    assert eff["resolved_frame"] == 40
    assert eff["resolved_frame_domain"] == "clip_local"
    _c(client, pid, "timeline.anim.set",
       {"timeline_id": t["id"], "clip_id": right["id"],
        "param": "pos_x", "frame": 4, "value": 5.0})
    assert _kf(_chan(_channels(client, pid, t["id"], right["id"]),
                     "pos_x"), 40)["value"] == 5.0


def test_source_content_domain_round_trip(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    # Explicit source-frame edit on a source_content channel (1:1 fps)
    _c(client, pid, "timeline.anim.set",
       {"timeline_id": t["id"], "clip_id": cid, "param": "rotation_deg",
        "frame": 36, "value": 45.0, "frame_domain": "source_content"})
    rot = _chan(_channels(client, pid, t["id"], cid), "rotation_deg")
    assert _kf(rot, 36)["value"] == 45.0
    # clip_local frame on a source_content channel converts (24fps:1:1)
    r = _p(client, pid, "timeline.anim.set",
           {"timeline_id": t["id"], "clip_id": cid,
            "param": "rotation_deg", "frame": 12, "value": 9.0,
            "frame_domain": "clip_local"})
    assert r["resolved_anim"]["operations"][0][
        "resolved_frame_domain"] == "source_content"


def test_channel_domain_verbatim_frame(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    # frame_domain "channel" writes the stored frame verbatim even on a
    # negative-origin channel after a split.
    _c(client, pid, "timeline.clip.split",
       {"timeline_id": t["id"], "clip_id": cid, "at_frame": 36})
    clips = _detail(client, pid, t["id"])["clips"]
    right = next(c for c in clips if c["id"] != cid)
    _c(client, pid, "timeline.anim.set",
       {"timeline_id": t["id"], "clip_id": right["id"],
        "param": "pos_x", "frame": 70, "value": 1.0,
        "frame_domain": "channel"})
    assert _kf(_chan(_channels(client, pid, t["id"], right["id"]),
                     "pos_x"), 70)["value"] == 1.0


# ---------- I3-D: channel enablement, reset, interpolation ----------

def test_anim_enable_disable_reenable(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.enable",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "enabled": False})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert pos["enabled"] is False
    assert len(pos["keys"]) == 3  # keys preserved, not deleted
    # disabled channel → static fallback (None → param default)
    assert _eval(client, cid, 24)["pos_x"] == 0.0
    _c(client, pid, "timeline.anim.enable",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "enabled": True})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert pos["enabled"] is True
    assert [k["id"] for k in pos["keys"]] == ["k0", "k1", "k2"]
    assert _eval(client, cid, 24)["pos_x"] == 24.0


def test_anim_reset_clears_keys_preserves_static(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.reset",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x"})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert pos["keys"] == [] and pos["id"] == "ch-pos"
    assert pos["enabled"] is True
    # the channel survives as a static-fallback carrier
    assert _eval(client, cid, 24)["pos_x"] == 0.0


def test_anim_reset_static_and_remove_channel(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.reset",
       {"timeline_id": t["id"], "clip_id": cid, "param": "opacity",
        "clear_keys": False, "reset_static": True})
    assert _chan(_channels(client, pid, t["id"], cid),
                 "opacity")["static_value"] is None
    _c(client, pid, "timeline.anim.reset",
       {"timeline_id": t["id"], "clip_id": cid, "param": "opacity",
        "remove_channel": True})
    assert _chan(_channels(client, pid, t["id"], cid),
                 "opacity") is None


def test_anim_reset_preview_is_explicit(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    r = _p(client, pid, "timeline.anim.reset",
           {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x"})
    eff = r["resolved_anim"]["operations"][0]
    assert eff["action"] == "reset_channel"
    assert eff["removed_keyframes"] == 3
    assert eff["destructive"] is True
    # ...and nothing actually changed
    assert len(_chan(_channels(client, pid, t["id"], cid),
                     "pos_x")["keys"]) == 3


def test_anim_interp_key_and_channel(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    for mode in ("hold", "linear", "ease_in_out"):
        _c(client, pid, "timeline.anim.interp",
           {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
            "key_id": "k0", "interp": mode})
        pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
        assert _kf(pos, 0)["interp"] == mode
        # channel-wide
        _c(client, pid, "timeline.anim.interp",
           {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
            "interp": mode})
        pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
        assert all(k["interp"] == mode for k in pos["keys"])
    # hold semantics actually evaluate
    _c(client, pid, "timeline.anim.interp",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "interp": "hold"})
    assert _eval(client, cid, 12)["pos_x"] == 0.0
    # ease_in_out midpoint == halfway for the symmetric segment
    _c(client, pid, "timeline.anim.interp",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": "k0", "interp": "ease_in_out"})
    assert _eval(client, cid, 12)["pos_x"] == 12.0


def test_anim_interp_empty_channel_rejected(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.interp",
       {"timeline_id": t["id"], "clip_id": cid, "param": "opacity",
        "interp": "hold"}, expect=422)


# ---------- I3-E: governed preview + commit ----------

def test_preview_is_non_mutating(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    rev0 = _tl_rev(client, pid, t["id"])
    rows0 = _rows(client, cid)
    r = _p(client, pid, "timeline.anim.set",
           {"timeline_id": t["id"], "clip_id": cid, "param": "pos_y",
            "frame": 8, "value": 2.0})
    assert r["resolved_anim"]["operations"][0]["action"] == "create_key"
    assert r["resolved_timeline"]["revision"] == rev0
    assert _rows(client, cid) == rows0           # no rows written
    assert _tl_rev(client, pid, t["id"]) == rev0  # no revision advance
    # no channel materialized just to preview
    assert _chan(_channels(client, pid, t["id"], cid), "pos_y") is None


def test_stale_timeline_revision_rejected(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    r = _p(client, pid, "timeline.transform.set",
           {"timeline_id": t["id"], "clip_id": cid,
            "values": {"pos_y": 9.0}})
    pinned = r["resolved_timeline"]
    # another committed timeline edit makes the pinned preview stale
    _c(client, pid, "timeline.anim.enable",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "enabled": False})
    _c(client, pid, "timeline.transform.set",
       {"timeline_id": t["id"], "clip_id": cid, "values": {"pos_y": 9.0},
        "expected_timeline": pinned}, expect=422)
    # a fresh preview re-pins and commits fine
    r2 = _p(client, pid, "timeline.transform.set",
            {"timeline_id": t["id"], "clip_id": cid,
             "values": {"pos_y": 9.0}})
    _c(client, pid, "timeline.transform.set",
       {"timeline_id": t["id"], "clip_id": cid, "values": {"pos_y": 9.0},
        "expected_timeline": r2["resolved_timeline"]})


def test_project_revision_conflict_and_idempotent_replay(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    payload = {"timeline_id": t["id"], "clip_id": cid,
               "values": {"pos_y": 1.0}}
    # wrong project revision → 409
    r = client.post(f"/api/projects/{pid}/commands/commit",
                    json={"command_type": "timeline.transform.set",
                          "payload": payload, "scope": "project",
                          "expected_revision": _rev(client, pid) + 5,
                          "idempotency_key": "i3-conflict-1"})
    assert r.status_code == 409
    # replay with the same key returns the recorded outcome
    _c(client, pid, "timeline.transform.set", payload,
       key="i3-replay-1")
    r2 = _c(client, pid, "timeline.transform.set", payload,
            key="i3-replay-1")
    assert r2.get("idempotent_replay") is True
    assert _chan(_channels(client, pid, t["id"], cid),
                 "pos_y")["static_value"] == 1.0


def test_command_audit_records_anim_ops(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.move",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": "k2", "frame": 20})
    from app.db.models import AuditEvent, CommandTransaction, CreativeCommand
    with client.app.state.session_factory() as s:
        cmd = s.query(CreativeCommand).filter_by(
            command_type="timeline.anim.move").one()
        txn = s.query(CommandTransaction).filter_by(
            command_id=cmd.id).one()
        ev = s.query(AuditEvent).filter_by(
            event_type="command.committed").order_by(
            AuditEvent.created_at.desc()).first()
    ops = txn.audit_json["after"]["anim_ops"]
    assert ops[0]["op"] == "anim.move" and ops[0]["key_id"] == "k2"
    assert ops[0]["resolved_frame"] == 20
    assert ev.payload_json["command_id"] == cmd.id


# ---------- I3-F: revision + undo/redo ----------

def test_individual_edit_undo_redo(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    rev0 = _tl_rev(client, pid, t["id"])
    _c(client, pid, "timeline.anim.move",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": "k1", "frame": 40})
    assert _tl_rev(client, pid, t["id"]) == rev0 + 1
    _c(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert _kf(pos, 24)["id"] == "k1"  # identity preserved on restore
    _c(client, pid, "timeline.redo", {"timeline_id": t["id"]})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert _kf(pos, 40)["id"] == "k1"


def test_undo_restores_deleted_keyframe_and_identity(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.delete",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": "k1"})
    _c(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["id"] for k in pos["keys"]] == ["k0", "k1", "k2"]


def test_redo_invalidation_after_new_edit(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.transform.set",
       {"timeline_id": t["id"], "clip_id": cid, "values": {"pos_y": 1.0}})
    _c(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    _c(client, pid, "timeline.transform.set",
       {"timeline_id": t["id"], "clip_id": cid, "values": {"pos_y": 2.0}})
    _c(client, pid, "timeline.redo", {"timeline_id": t["id"]},
       expect=422)  # divergent edit invalidated redo


def test_historical_unanimated_snapshot_restore(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])  # no animation at all
    _c(client, pid, "timeline.clip.move",
       {"timeline_id": t["id"], "clip_id": cid, "start_frames": 10})
    _c(client, pid, "timeline.anim.set",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "frame": 0, "value": 9.0})
    # undo the anim edit → back to the unanimated snapshot
    _c(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    assert _chan(_channels(client, pid, t["id"], cid), "pos_x") is None


# ---------- I3-G: atomic batch editing ----------

def test_batch_multi_property_sequential(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    rev0 = _tl_rev(client, pid, t["id"])
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "transform.set", "clip_id": cid,
            "values": {"pos_y": 3.0}},
           {"op": "anim.move", "clip_id": cid, "param": "pos_x",
            "key_id": "k1", "frame": 30},
           # sequentially targets the channel created... no —
           # targets the pre-existing pos_x channel
           {"op": "anim.interp", "clip_id": cid, "param": "pos_x",
            "interp": "ease_in_out"}]})
    chans = _channels(client, pid, t["id"], cid)
    assert _chan(chans, "pos_y")["static_value"] == 3.0
    pos = _chan(chans, "pos_x")
    assert _kf(pos, 30)["id"] == "k1"
    assert all(k["interp"] == "ease_in_out" for k in pos["keys"])
    assert _tl_rev(client, pid, t["id"]) == rev0 + 1  # ONE revision


def test_batch_channel_created_then_reused(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    # op 1 creates the pos_y channel (first key); op 2 adds a second
    # key to the SAME staged channel — deterministic intra-batch
    # channel references work.
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "anim.set", "clip_id": cid, "param": "pos_y",
            "frame": 0, "value": 0.0},
           {"op": "anim.set", "clip_id": cid, "param": "pos_y",
            "frame": 20, "value": 10.0}]})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_y")
    assert [k["frame"] for k in pos["keys"]] == [0, 20]
    assert _eval(client, cid, 10)["pos_y"] == 5.0


def test_batch_multi_clip_same_timeline(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    c1 = _anim_clip(client, pid, t["id"], sha="c1" * 32, name="a.mp4")
    c2 = _anim_clip(client, pid, t["id"], sha="c2" * 32, name="b.mp4",
                    tag="-b")
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "anim.enable", "clip_id": c1, "param": "pos_x",
            "enabled": False},
           {"op": "transform.set", "clip_id": c2,
            "values": {"opacity": 0.2}}]})
    assert _chan(_channels(client, pid, t["id"], c1),
                 "pos_x")["enabled"] is False
    assert _chan(_channels(client, pid, t["id"], c2),
                 "opacity")["static_value"] == 0.2


def test_batch_rollback_no_partial_mutation(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    rev0 = _tl_rev(client, pid, t["id"])
    rows0 = _rows(client, cid)
    # middle operation is invalid → NOTHING survives
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "transform.set", "clip_id": cid,
            "values": {"pos_y": 3.0}},
           {"op": "anim.delete", "clip_id": cid, "param": "pos_x",
            "key_id": "nonexistent"},
           {"op": "anim.enable", "clip_id": cid, "param": "pos_x",
            "enabled": False}]}, expect=422)
    assert _rows(client, cid) == rows0
    assert _tl_rev(client, pid, t["id"]) == rev0
    # invalid FIRST operation
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "anim.set", "clip_id": cid, "param": "pos_x",
            "frame": 24, "value": 1.0},  # collision, no replace
           {"op": "transform.set", "clip_id": cid,
            "values": {"pos_y": 3.0}}]}, expect=422)
    # invalid FINAL operation
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "transform.set", "clip_id": cid,
            "values": {"pos_y": 3.0}},
           {"op": "anim.enable", "clip_id": cid, "param": "scale_x",
            "enabled": False}]}, expect=422)  # no scale_x channel
    assert _rows(client, cid) == rows0
    assert _tl_rev(client, pid, t["id"]) == rev0


def test_batch_envelope_limits(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": []}, expect=422)
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "transform.reset", "clip_id": cid,
            "params": ["pos_x"]}] * (anim_store.BATCH_MAX_OPS + 1)},
       expect=422)
    # exactly the bound is legal
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "transform.reset", "clip_id": cid,
            "params": ["pos_x"]}] * anim_store.BATCH_MAX_OPS})
    # cross-timeline member refuses
    t2 = _tl(client, pid, "Other")
    c2 = _clip(client, pid, t2["id"], sha="d4" * 32)
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "transform.set", "clip_id": c2,
            "values": {"pos_x": 1.0}}]}, expect=404)


def test_batch_preview_and_single_undo(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    rev0 = _tl_rev(client, pid, t["id"])
    r = _p(client, pid, "timeline.anim.batch",
           {"timeline_id": t["id"], "operations": [
               {"op": "anim.move", "clip_id": cid, "param": "pos_x",
                "key_id": "k1", "frame": 30},
               {"op": "anim.delete", "clip_id": cid, "param": "pos_x",
                "key_id": "k2"}]})
    assert len(r["resolved_anim"]["operations"]) == 2
    assert r["resolved_anim"]["operations"][1]["destructive"] is True
    assert _tl_rev(client, pid, t["id"]) == rev0  # preview untouched
    _c(client, pid, "timeline.anim.batch",
       {"timeline_id": t["id"], "operations": [
           {"op": "anim.move", "clip_id": cid, "param": "pos_x",
            "key_id": "k1", "frame": 30},
           {"op": "anim.delete", "clip_id": cid, "param": "pos_x",
            "key_id": "k2"}]})
    assert _tl_rev(client, pid, t["id"]) == rev0 + 1
    # one coherent undo restores BOTH staged effects
    _c(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [(k["id"], k["frame"]) for k in pos["keys"]] == [
        ("k0", 0), ("k1", 24), ("k2", 48)]
    _c(client, pid, "timeline.redo", {"timeline_id": t["id"]})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [(k["id"], k["frame"]) for k in pos["keys"]] == [
        ("k0", 0), ("k1", 30)]


# ---------- lifecycle compatibility ----------

def test_edit_after_trim_boundary_keys(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.clip.trim",
       {"timeline_id": t["id"], "clip_id": cid,
        "in_frame": 10, "out_frame": 50})
    # the out-edge boundary key (channel frame 40 = kept extent) was
    # inserted + id-stamped by the I2 hook — edit it by identity
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    boundary = next(k for k in pos["keys"] if k["frame"] == 40)
    _c(client, pid, "timeline.anim.move",
       {"timeline_id": t["id"], "clip_id": cid, "param": "pos_x",
        "key_id": boundary["id"], "frame": 12})
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert any(k["frame"] == 12 for k in pos["keys"])


def test_edit_duplicated_clip_independent(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "timeline.clip.duplicate",
       {"timeline_id": t["id"], "clip_id": cid})
    clips = _detail(client, pid, t["id"])["clips"]
    dup = next(c for c in clips if c["id"] != cid)
    _c(client, pid, "timeline.anim.delete",
       {"timeline_id": t["id"], "clip_id": dup["id"],
        "param": "pos_x", "key_id":
        _chan(dup["animation"]["channels"], "pos_x")["keys"][0]["id"]})
    # original untouched; dup has its own independent identities
    assert len(_chan(_channels(client, pid, t["id"], cid),
                     "pos_x")["keys"]) == 3
    assert len(_chan(_channels(client, pid, t["id"], dup["id"]),
                     "pos_x")["keys"]) == 2


def test_project_duplication_independent_animation(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _c(client, pid, "project.duplicate", {"name": "Copy"})
    pid2 = next(p["id"] for p in client.get("/api/projects").json()
                if p["name"] == "Copy")
    t2 = client.get(f"/api/projects/{pid2}/timelines").json()[0]
    cid2 = _detail(client, pid2, t2["id"])["clips"][0]["id"]
    _c(client, pid2, "timeline.transform.set",
       {"timeline_id": t2["id"], "clip_id": cid2,
        "values": {"pos_x": 77.0}})
    # original project's clip untouched
    pos = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert pos["static_value"] is None
    assert _eval(client, cid, 24)["pos_x"] == 24.0


def test_command_state_backup_roundtrip(client):
    """Animation authored by I3 commands serializes + restores through
    the existing backup path verbatim (format v8, unchanged)."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _c(client, pid, "timeline.anim.set",
       {"timeline_id": t["id"], "clip_id": cid, "param": "scale_x",
        "frame": 4, "value": 2.0, "interp": "hold"})
    _c(client, pid, "timeline.transform.set",
       {"timeline_id": t["id"], "clip_id": cid,
        "values": {"opacity": 0.4}})
    # the snapshot restore path (undo) must round-trip the exact state
    rows = _rows(client, cid)
    _c(client, pid, "timeline.transform.set",
       {"timeline_id": t["id"], "clip_id": cid,
        "values": {"opacity": 0.9}})
    _c(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    assert _rows(client, cid) == rows
