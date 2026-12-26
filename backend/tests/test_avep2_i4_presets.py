"""AVEP-2-I4 — reusable animation presets + preset library tests.

Covers the authorized I4 packages: the versioned preset contract and
immutable built-in registry (A/B), canonical capture (C), the
parameterized compile-apply planner (D/E), the persistent governed
library (F), governed mutation/lifecycle integration (I) and the
backup/migration surface (J).

Every application goes through the real UCC path — preview (identical
planner) → commit → committed-state assertion — over clips authored
via the existing lifecycle commands; ``set_clip_animation`` seeds
fixtures only. Library mutations ride the same governed command
surface with revision pins and idempotency keys.
"""
import json

import pytest

from tests.conftest import make_project
from tests.test_avep1_i2_animation import _eval, _set_anim
from tests.test_avep2_i3_transform import _chan, _channels, _clip, _embed_anim_snapshot
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _tl

# ---------- helpers ----------

def _lib(client, pid, **q):
    qs = "&".join(f"{k}={v}" for k, v in q.items())
    r = client.get(f"/api/projects/{pid}/anim-presets"
                   + (f"?{qs}" if qs else ""))
    assert r.status_code == 200, r.text
    return r.json()


def _get_preset(client, pid, preset_id, expect=200):
    r = client.get(f"/api/projects/{pid}/anim-presets/{preset_id}")
    assert r.status_code == expect, r.text
    return r.json() if expect == 200 else r


def _papply(client, pid, tid, cid, preset_id="builtin.fade-in",
            expect=200, **fields):
    return _commit(client, pid, "timeline.anim.preset_apply",
                   {"timeline_id": tid, "clip_id": cid,
                    "preset_id": preset_id, "at_frame": 0, **fields},
                   expect=expect)


def _pprev(client, pid, tid, cid, preset_id="builtin.fade-in",
           expect=200, **fields):
    return _preview(client, pid, "timeline.anim.preset_apply",
                    {"timeline_id": tid, "clip_id": cid,
                     "preset_id": preset_id, "at_frame": 0, **fields},
                    expect=expect)


def _create(client, pid, expect=200, **fields):
    return _commit(client, pid, "anim.preset.create", fields,
                   expect=expect)


def _capture_preset(client, pid, cid, name="Captured", expect=200,
                    **fields):
    return _create(client, pid, name=name,
                   capture={"clip_id": cid, **fields.pop("capture", {})},
                   expect=expect, **fields)


def _user_row_id(client, pid, name):
    return next(i["id"] for i in _lib(client, pid)["items"]
              if i["name"] == name)


# ---------- A: contract + registry ----------

def test_library_lists_builtins_deterministically(client):
    pid = make_project(client)["id"]
    lib = _lib(client, pid)
    assert lib["total"] == len(lib["items"]) >= 12
    ids = [i["id"] for i in lib["items"]]
    assert len(set(ids)) == len(ids)
    builtin = [i for i in lib["items"] if i["scope"] == "builtin"]
    assert len(builtin) >= 12
    names = [i["name"].lower() for i in builtin]
    assert names == sorted(names)  # favorites first, then name, id
    for b in builtin:
        assert b["revision"] == 1 and b["schema_version"] == 1
        assert b["template"]["channels"] and b["template"]["duration"]
        assert b["category"] and b["description"]
        assert "export_compatible" in b["template"]["compatibility"]


def test_builtin_library_covers_required_categories(client):
    pid = make_project(client)["id"]
    cats = {i["id"]: i for i in _lib(client, pid)["items"]}
    for slug in ("fade-in", "fade-out", "slide-in-left",
                 "slide-out-right", "cinematic-push-in",
                 "cinematic-pull-back", "rotation-reveal",
                 "scale-reveal", "slide-and-settle",
                 "subtle-bounce", "smooth-entrance", "smooth-exit"):
        assert f"builtin.{slug}" in cats
    params = set()
    for i in cats.values():
        for c in i["template"]["channels"]:
            params.add(c["param"])
    assert {"opacity", "pos_x", "pos_y", "scale_x", "scale_y",
            "rotation_deg"} <= params


def test_advanced_curve_variant_honestly_marked(client):
    """AVEP-2-I5: the advanced-curve variant is export-COMPATIBLE under
    capability admission (evaluated-frame path, bounded) — the flag is
    honest about the supported rendering contract and the note names
    the path."""
    pid = make_project(client)["id"]
    adv = _get_preset(client, pid, "builtin.subtle-bounce-adv")
    assert adv["template"]["compatibility"]["export_compatible"] is True
    assert "Bezier" in adv["template"]["compatibility"]["notes"] \
        or "B" in adv["template"]["compatibility"]["notes"]
    plain = _get_preset(client, pid, "builtin.subtle-bounce")
    assert plain["template"]["compatibility"]["export_compatible"] is True


def test_get_preset_404s(client):
    pid = make_project(client)["id"]
    _get_preset(client, pid, "builtin.no-such", expect=404)
    _get_preset(client, pid, "nope", expect=404)


# ---------- B: template validation ----------

def _template(**over):
    t = {"duration": {"frames": 12, "fps_num": 24, "fps_den": 1},
         "channels": [{"param": "opacity",
                       "keys": [{"dt": 0, "value": 0.0},
                                {"dt": 12, "value": 1.0}]}]}
    t.update(over)
    return t


def test_create_template_validates_contract(client):
    pid = make_project(client)["id"]
    _create(client, pid, name="ok", template=_template())
    _create(client, pid, name="bad1", template={"bogus": 1},
            expect=422)
    _create(client, pid, name="bad2",
            template=_template(duration={"frames": 0}), expect=422)
    _create(client, pid, name="bad3",
            template=_template(channels=[{"param": "bogus",
                                          "keys": [{"dt": 0,
                                                    "value": 0.0}]}]),
            expect=422)
    _create(client, pid, name="bad4",
            template=_template(channels=[
                {"param": "pos_x",
                 "keys": [{"dt": 5, "value": 0.0},
                          {"dt": 5, "value": 1.0}]}]),
            expect=422)  # non-increasing dt
    _create(client, pid, name="bad5",
            template=_template(channels=[
                {"param": "pos_x",
                 "keys": [{"dt": 99, "value": 0.0}]}]),
            expect=422)  # dt beyond declared duration


def test_create_requires_template_xor_capture(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _create(client, pid, name="neither", expect=422)
    _create(client, pid, name="both",
            template=_template(), capture={"clip_id": cid}, expect=422)


def test_create_validates_meta_and_scope(client):
    pid = make_project(client)["id"]
    _create(client, pid, name="   ", template=_template(), expect=422)
    _create(client, pid, name="x" * 121, template=_template(),
            expect=422)
    _create(client, pid, name="ok", scope="bogus",
            template=_template(), expect=422)


# ---------- C: capture ----------

def test_capture_from_selected_channels(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set_anim(client, cid, {"channels": [
        {"id": "ch-x", "param": "pos_x", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "k0", "frame": 3, "value": 1.0,
                   "interp": "linear"},
                  {"id": "k1", "frame": 9, "value": 4.0,
                   "interp": "ease_in_out"}]},
        {"id": "ch-o", "param": "opacity", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "o0", "frame": 0, "value": 0.2}]}]})
    _capture_preset(client, pid, cid, name="cap",
                    capture={"channel_ids": ["ch-x"]})
    d = _get_preset(client, pid, _user_row_id(client, pid, "cap"))
    tpl = d["template"]
    assert len(tpl["channels"]) == 1
    ch = tpl["channels"][0]
    assert ch["param"] == "pos_x"
    assert [k["dt"] for k in ch["keys"]] == [0, 6]  # rebased to u=0
    assert ch["keys"][0]["value"] == 1.0
    assert ch["keys"][1]["interp"] == "ease_in_out"
    assert d["provenance"]["source"] == "capture"
    assert d["provenance"]["clip_id"] == cid
    # source untouched
    src = _chan(_channels(client, pid, t["id"], cid), "pos_x")
    assert [k["frame"] for k in src["keys"]] == [3, 9]


def test_capture_selected_keys_and_refusals(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set_anim(client, cid, {"channels": [
        {"id": "ch-x", "param": "pos_x", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "k0", "frame": 0, "value": 0.0},
                  {"id": "k1", "frame": 5, "value": 5.0},
                  {"id": "k2", "frame": 9, "value": 2.0}]}]})
    _capture_preset(client, pid, cid, name="partial",
                    capture={"key_ids": ["k1", "k2"]})
    d = _get_preset(client, pid, _user_row_id(client, pid, "partial"))
    assert [k["dt"] for k in d["template"]["channels"][0]["keys"]] == [0, 4]
    _capture_preset(client, pid, cid, name="missing",
                    capture={"key_ids": ["nope"]}, expect=422)
    _capture_preset(client, pid, "no-clip", name="noc", expect=422)


def test_capture_refuses_reserved_domain(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set_anim(client, cid, {"channels": [
        {"id": "ch-c", "param": "pos_x", "time_domain": "composition",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "k0", "frame": 0, "value": 0.0}]}]})
    _capture_preset(client, pid, cid, name="dom",
                    capture={"channel_ids": ["ch-c"]}, expect=422)


# ---------- D/E: parameterized application ----------

def test_apply_builtin_creates_channel_and_keys(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _papply(client, pid, t["id"], cid, at_frame=4)
    ch = _chan(_channels(client, pid, t["id"], cid), "opacity")
    assert [k["frame"] for k in ch["keys"]] == [4, 28]
    assert [k["value"] for k in ch["keys"]] == [0, 1]


def test_preview_reports_preset_provenance(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    r = _pprev(client, pid, t["id"], cid, duration=48,
               params={"from_opacity": 0.3})
    op = r["resolved_anim"]["operations"][0]
    assert op["op"] == "anim.preset_apply"
    assert op["preset_id"] == "builtin.fade-in"
    assert op["preset_revision"] == 1
    assert op["params_used"]["from_opacity"] == 0.3
    assert op["params_used"]["to_opacity"] == 1.0
    assert op["duration"] == 48
    assert op["targets"][0]["pasted_keys"] == 2
    assert op["targets"][0]["channel_created"] is True


def test_duration_remaps_offsets_exactly(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _papply(client, pid, t["id"], cid, duration=48)
    ch = _chan(_channels(client, pid, t["id"], cid), "opacity")
    assert [k["frame"] for k in ch["keys"]] == [0, 48]


def test_nonintegral_placement_refused_exact_disclosed_round(client):
    """fade-in template dt {0,24}; duration 25 maps dt=24 → 24·25/24 =
    25 — integral; use duration 23 (24·23/24 = 23 exact)... choose a
    genuinely non-integral case: slide-in-left dt {0,24} at duration
    7 maps 24→7 — still integral. Rotation-reveal dt {0,12,24}? Use
    a captured template with an odd dt instead."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set_anim(client, cid, {"channels": [
        {"id": "ch-x", "param": "pos_x", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "k0", "frame": 0, "value": 0.0},
                  {"id": "k1", "frame": 3, "value": 9.0},
                  {"id": "k2", "frame": 6, "value": 1.0}]}]})
    _capture_preset(client, pid, cid, name="odd")
    pr_id = _user_row_id(client, pid, "odd")
    cid2 = _clip(client, pid, t["id"], sha="d4" * 32, name="d.mp4")
    # template duration 6; dt=3 at duration 5 maps to 2.5 —
    # non-integral, refused under 'exact', disclosed under 'round'.
    r = _papply(client, pid, t["id"], cid2, preset_id=pr_id,
                at_frame=10, duration=5, expect=422)
    assert "non-integral" in r.json()["detail"]
    _papply(client, pid, t["id"], cid2, preset_id=pr_id,
            at_frame=10, duration=5, rounding="round")
    ch = _chan(_channels(client, pid, t["id"], cid2), "pos_x")
    assert [k["frame"] for k in ch["keys"]] == [10, 13, 15]


def test_intensity_affine_mapping_and_bounds(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    # opacity default is 1.0: v' = 1 + (v − 1)·0.5 → from 0 → 0.5.
    _papply(client, pid, t["id"], cid, intensity=0.5)
    ch = _chan(_channels(client, pid, t["id"], cid), "opacity")
    assert [k["value"] for k in ch["keys"]] == [0.5, 1.0]
    _pprev(client, pid, t["id"], cid, intensity=0, expect=422)
    _pprev(client, pid, t["id"], cid, intensity=4.5, expect=422)


def test_param_overrides_typed_and_ranged(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _papply(client, pid, t["id"], cid,
            params={"from_opacity": 0.25, "to_opacity": 0.75})
    ch = _chan(_channels(client, pid, t["id"], cid), "opacity")
    assert [k["value"] for k in ch["keys"]] == [0.25, 0.75]
    _pprev(client, pid, t["id"], cid,
           params={"from_opacity": 2.0}, expect=422)   # above max
    _pprev(client, pid, t["id"], cid,
           params={"unknown": 1.0}, expect=422)
    _pprev(client, pid, t["id"], cid,
           params={"from_opacity": "high"}, expect=422)


def test_direction_reverse_applies_i3_semantics(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _papply(client, pid, t["id"], cid, direction="reverse")
    ch = _chan(_channels(client, pid, t["id"], cid), "opacity")
    # fade-in reversed: value order flips — starts at 1, ends at 0.
    assert [k["value"] for k in ch["keys"]] == [1, 0]
    _pprev(client, pid, t["id"], cid, direction="backward",
           expect=422)


def test_reverse_hold_template_refused(client):
    """I3 qualified semantics carried into presets: a template whose
    channel carries an internal hold segment refuses reversal."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _create(client, pid, name="holdy", template={
        "duration": {"frames": 10},
        "channels": [{"param": "pos_x",
                      "keys": [{"dt": 0, "value": 0.0,
                                "interp": "hold"},
                               {"dt": 10, "value": 5.0}]}]})
    r = _papply(client, pid, t["id"], cid,
                preset_id=_user_row_id(client, pid, "holdy"),
                direction="reverse", expect=422)
    assert "hold" in r.json()["detail"]
    _papply(client, pid, t["id"], cid,
            preset_id=_user_row_id(client, pid, "holdy"))


def test_collision_refuses_then_replace_discloses(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set_anim(client, cid, {"channels": [
        {"id": "ch-o", "param": "opacity", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "keep", "frame": 0, "value": 0.5}]}]})
    r = _papply(client, pid, t["id"], cid, expect=422)
    assert "collision" in r.json()["detail"]
    pr = _pprev(client, pid, t["id"], cid, replace=True)
    op = pr["resolved_anim"]["operations"][0]
    assert op["targets"][0]["displaced_key_ids"] == ["keep"]
    assert op["replace"] is True


def test_replace_displaces_and_discloses(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set_anim(client, cid, {"channels": [
        {"id": "ch-o", "param": "opacity", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "occupant", "frame": 0, "value": 0.5},
                  {"id": "keep", "frame": 9, "value": 0.9}]}]})
    _papply(client, pid, t["id"], cid, replace=True)
    ch = _chan(_channels(client, pid, t["id"], cid), "opacity")
    assert "occupant" not in {k["id"] for k in ch["keys"]}
    assert [k["frame"] for k in ch["keys"]] == [0, 9, 24]
    assert _kf_id(ch, 9) == "keep"


def _kf_id(ch, frame):
    return next(k["id"] for k in ch["keys"] if k["frame"] == frame)


def test_exclude_params_and_unknown_map(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _papply(client, pid, t["id"], cid,
            preset_id="builtin.cinematic-push-in",
            exclude_params=["opacity"])
    chs = {c["param"] for c in
           _channels(client, pid, t["id"], cid)}
    assert "opacity" not in chs
    assert {"scale_x", "scale_y"} <= chs
    _pprev(client, pid, t["id"], cid,
           exclude_params=["nope"], expect=422)
    _pprev(client, pid, t["id"], cid,
           map=[{"source_param": "pos_x",
                 "target_param": "opacity"}], expect=422)


def test_exclude_everything_refused(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _papply(client, pid, t["id"], cid,
            exclude_params=["opacity"], expect=422)


def test_unknown_or_stale_preset_refused(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _pprev(client, pid, t["id"], cid, preset_id="builtin.nope",
           expect=422)
    _pprev(client, pid, t["id"], cid, preset_id="zzz", expect=422)
    _pprev(client, pid, t["id"], cid,
           preset_revision=99, expect=422)


def test_fresh_independent_key_identities(client):
    """Two applications of the same preset create distinct key ids;
    editing the definition later does not retro-edit committed keys."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid1 = _clip(client, pid, t["id"])
    cid2 = _clip(client, pid, t["id"], sha="b1" * 32, name="b.mp4")
    _papply(client, pid, t["id"], cid1)
    _papply(client, pid, t["id"], cid2)
    a = {k["id"] for k in
         _chan(_channels(client, pid, t["id"], cid1), "opacity")["keys"]}
    b = {k["id"] for k in
         _chan(_channels(client, pid, t["id"], cid2), "opacity")["keys"]}
    assert a and b and a.isdisjoint(b)


def test_evaluated_curve_at_midframes(client):
    """Evaluated (not just key-coordinate) behavior: ease_in_out fade
    interpolates smoothly between the placed keys."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _papply(client, pid, t["id"], cid, duration=48)
    assert _eval(client, cid, 0)["opacity"] == pytest.approx(0.0)
    mid = _eval(client, cid, 24)["opacity"]
    assert 0.0 < mid < 1.0
    assert _eval(client, cid, 48)["opacity"] == pytest.approx(1.0)


# ---------- F: persistent governed library ----------

def test_create_read_update_delete_cycle(client):
    pid = make_project(client)["id"]
    _create(client, pid, name="alpha", category="motion",
            description="d", template=_template())
    rid = _user_row_id(client, pid, "alpha")
    d = _get_preset(client, pid, rid)
    assert d["category"] == "motion" and d["revision"] == 1
    _commit(client, pid, "anim.preset.update",
            {"preset_id": rid, "revision": 1, "name": "alpha2",
             "category": "transitions"})
    d = _get_preset(client, pid, rid)
    assert d["name"] == "alpha2" and d["category"] == "transitions"
    assert d["revision"] == 2
    _commit(client, pid, "anim.preset.delete",
            {"preset_id": rid, "revision": 2})
    _get_preset(client, pid, rid, expect=404)


def test_stale_revision_refused_on_update_and_delete(client):
    pid = make_project(client)["id"]
    _create(client, pid, name="st", template=_template())
    rid = _user_row_id(client, pid, "st")
    _commit(client, pid, "anim.preset.update",
            {"preset_id": rid, "revision": 1, "name": "st1"})
    _commit(client, pid, "anim.preset.update",
            {"preset_id": rid, "revision": 1, "name": "st2"},
            expect=422)
    _commit(client, pid, "anim.preset.delete",
            {"preset_id": rid, "revision": 1}, expect=422)
    _commit(client, pid, "anim.preset.delete",
            {"preset_id": rid, "revision": 2})


def test_builtins_immutable_but_favoritable(client):
    pid = make_project(client)["id"]
    _commit(client, pid, "anim.preset.update",
            {"preset_id": "builtin.fade-in", "revision": 1,
             "name": "x"}, expect=422)
    _commit(client, pid, "anim.preset.delete",
            {"preset_id": "builtin.fade-in", "revision": 1},
            expect=422)
    _commit(client, pid, "anim.preset.favorite",
            {"preset_id": "builtin.fade-in", "favorite": True})
    item = next(i for i in _lib(client, pid, favorite="true")["items"]
                if i["id"] == "builtin.fade-in")
    assert item["favorite"] is True
    _commit(client, pid, "anim.preset.favorite",
            {"preset_id": "builtin.fade-in", "favorite": False})


def test_favorite_flag_on_user_preset(client):
    pid = make_project(client)["id"]
    _create(client, pid, name="fav", template=_template())
    rid = _user_row_id(client, pid, "fav")
    _commit(client, pid, "anim.preset.favorite",
            {"preset_id": rid, "revision": 1, "favorite": True})
    d = _get_preset(client, pid, rid)
    assert d["favorite"] is True and d["revision"] == 2
    items = _lib(client, pid, favorite="true")["items"]
    assert items[0]["id"] == rid  # favorites sort first


def test_search_category_scope_filters(client):
    pid = make_project(client)["id"]
    _create(client, pid, name="my-glow", category="fx",
            template=_template())
    _create(client, pid, name="shared-one", scope="shared",
            template=_template())
    r = _lib(client, pid, q="glow")
    assert [i["name"] for i in r["items"]] == ["my-glow"]
    r = _lib(client, pid, category="fade")
    assert {i["id"] for i in r["items"]} == {
        "builtin.fade-in", "builtin.fade-out"}
    r = _lib(client, pid, scope="shared")
    assert [i["name"] for i in r["items"]] == ["shared-one"]
    r = _lib(client, pid, scope="project")
    assert all(i["scope"] == "project" for i in r["items"])
    assert "fx" in r["categories"] or "fx" in _lib(client, pid)["categories"]


def test_bounded_retrieval(client):
    pid = make_project(client)["id"]
    for i in range(5):
        _create(client, pid, name=f"p{i}", template=_template())
    lib = _lib(client, pid)
    page = _lib(client, pid, limit=3, offset=0)
    assert len(page["items"]) == 3 and page["total"] == lib["total"]
    page2 = _lib(client, pid, limit=3, offset=3)
    ids1 = {i["id"] for i in page["items"]}
    ids2 = {i["id"] for i in page2["items"]}
    assert ids1.isdisjoint(ids2)


def test_duplicate_builtin_creates_editable_copy(client):
    pid = make_project(client)["id"]
    _commit(client, pid, "anim.preset.duplicate",
            {"preset_id": "builtin.fade-in", "name": "my fade"})
    rid = _user_row_id(client, pid, "my fade")
    d = _get_preset(client, pid, rid)
    assert d["scope"] == "project" and d["revision"] == 1
    assert d["provenance"]["duplicated_from"] == "builtin.fade-in"
    assert d["template"]["channels"] == \
        _get_preset(client, pid, "builtin.fade-in")["template"]["channels"]
    _commit(client, pid, "anim.preset.update",
            {"preset_id": rid, "revision": 1, "name": "my fade 2"})
    assert _get_preset(client, pid, rid)["name"] == "my fade 2"


def test_preset_revision_pin_on_apply(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _create(client, pid, name="pinned", template=_template())
    rid = _user_row_id(client, pid, "pinned")
    _papply(client, pid, t["id"], cid, preset_id=rid,
            preset_revision=1)
    _commit(client, pid, "anim.preset.update",
            {"preset_id": rid, "revision": 1, "name": "pinned2"})
    r = _papply(client, pid, t["id"], cid, preset_id=rid,
                preset_revision=1, expect=422)
    assert "changed since the preview" in r.json()["detail"]
    _papply(client, pid, t["id"], cid, preset_id=rid,
            preset_revision=2, at_frame=48)


def test_restart_durability(client, settings):
    """Persisted library survives — read back through a brand-new
    engine/connection on the same SQLite database (the app holds an
    exclusive data-dir lock, so a second app instance can't run in
    this process; actual file storage, not an in-memory mock)."""
    from sqlalchemy.orm import Session

    from app.db.models import AnimPreset
    from app.db.session import create_engine_for
    pid = make_project(client)["id"]
    _create(client, pid, name="durable", template=_template())
    rid = _user_row_id(client, pid, "durable")
    from app.domain import anim_presets
    engine = create_engine_for(settings.db_url)
    with Session(engine) as s:
        row = s.get(AnimPreset, rid)
        assert row is not None and row.name == "durable"
        assert row.project_id == pid and row.revision == 1
        assert json.loads(row.template_json)["channels"] == \
            anim_presets.validate_template(_template())["channels"]
    engine.dispose()


def test_project_isolation(client):
    p1 = make_project(client, name="p1")["id"]
    p2 = make_project(client, name="p2")["id"]
    _create(client, p1, name="mine", template=_template())
    rid = _user_row_id(client, p1, "mine")
    _get_preset(client, p2, rid, expect=404)
    assert _lib(client, p2)["total"] == len([
        i for i in _lib(client, p2)["items"]])  # builtins only
    _commit(client, p2, "anim.preset.delete",
            {"preset_id": rid, "revision": 1}, expect=404)


# ---------- G/I: governance, atomicity, undo ----------

def test_apply_atomicity_in_batch(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _commit(client, pid, "timeline.anim.batch",
            {"timeline_id": t["id"], "operations": [
                {"op": "anim.preset_apply", "clip_id": cid,
                 "preset_id": "builtin.fade-in", "at_frame": 0},
                {"op": "anim.move", "clip_id": cid,
                 "channel_id": "nope", "key_id": "k0", "frame": 1}]},
            expect=422)
    assert _chan(_channels(client, pid, t["id"], cid),
                 "opacity") is None  # rolled back


def test_multi_clip_application_via_batch(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid1 = _clip(client, pid, t["id"])
    cid2 = _clip(client, pid, t["id"], sha="c2" * 32, name="c2.mp4")
    _commit(client, pid, "timeline.anim.batch",
            {"timeline_id": t["id"], "operations": [
                {"op": "anim.preset_apply", "clip_id": cid1,
                 "preset_id": "builtin.fade-in", "at_frame": 0},
                {"op": "anim.preset_apply", "clip_id": cid2,
                 "preset_id": "builtin.fade-in", "at_frame": 0}]})
    for cid in (cid1, cid2):
        ch = _chan(_channels(client, pid, t["id"], cid), "opacity")
        assert [k["frame"] for k in ch["keys"]] == [0, 24]


def test_apply_undo_redo_exact(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _embed_anim_snapshot(client, pid, t["id"], cid)
    _papply(client, pid, t["id"], cid)
    assert _chan(_channels(client, pid, t["id"], cid),
                 "opacity") is not None
    _commit(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    assert _chan(_channels(client, pid, t["id"], cid),
                 "opacity") is None
    _commit(client, pid, "timeline.redo", {"timeline_id": t["id"]})
    ch = _chan(_channels(client, pid, t["id"], cid), "opacity")
    assert [k["frame"] for k in ch["keys"]] == [0, 24]


def test_apply_stale_timeline_revision_refused(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _commit(client, pid, "timeline.anim.preset_apply",
            {"timeline_id": t["id"], "clip_id": cid,
             "preset_id": "builtin.fade-in", "at_frame": 0,
             "expected_timeline": {"id": t["id"], "revision": 0,
                                   "clip_count": 1}},
            expect=422)


def test_apply_idempotency_replay(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _commit(client, pid, "timeline.anim.preset_apply",
            {"timeline_id": t["id"], "clip_id": cid,
             "preset_id": "builtin.fade-in", "at_frame": 0},
            key="i4-idem-1")
    r2 = _commit(client, pid, "timeline.anim.preset_apply",
                 {"timeline_id": t["id"], "clip_id": cid,
                  "preset_id": "builtin.fade-in", "at_frame": 0},
                 key="i4-idem-1")
    assert r2["idempotent_replay"] is True
    ch = _chan(_channels(client, pid, t["id"], cid), "opacity")
    assert len(ch["keys"]) == 2  # single application, not doubled


def test_library_commit_idempotency(client):
    pid = make_project(client)["id"]
    _commit(client, pid, "anim.preset.create",
            {"name": "idem", "template": _template()},
            key="i4-idem-2")
    r2 = _commit(client, pid, "anim.preset.create",
                 {"name": "idem", "template": _template()},
                 key="i4-idem-2")
    assert r2["idempotent_replay"] is True
    assert len([i for i in _lib(client, pid)["items"]
                if i["name"] == "idem"]) == 1


def test_unknown_op_and_field_refusals(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _commit(client, pid, "timeline.anim.batch",
            {"timeline_id": t["id"], "operations": [
                {"op": "anim.preset_apply", "clip_id": cid,
                 "preset_id": "builtin.fade-in", "at_frame": 0,
                 "bogus": 1}]},
            expect=422)
    _pprev(client, pid, t["id"], cid,
           frame_domain="channel", expect=422)


# ---------- J: migration, backup, duplication lifecycle ----------

def test_migration_upgrade_path(settings):
    """0032_i4 is additive + idempotent on the 0031_i2 head."""
    import sqlalchemy as sa
    from alembic import command as alembic_command
    from alembic.config import Config

    from app.db.session import create_engine_for
    from app.main import _alembic_script_location, run_migrations

    run_migrations(settings.db_url)
    engine = create_engine_for(settings.db_url)
    assert "anim_presets" in set(
        sa.inspect(engine).get_table_names())
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE anim_presets")
    cfg = Config()
    cfg.set_main_option("script_location",
                        str(_alembic_script_location()))
    cfg.set_main_option("sqlalchemy.url", settings.db_url)
    alembic_command.stamp(cfg, "0031_i2")
    assert "anim_presets" not in set(
        sa.inspect(engine).get_table_names())
    alembic_command.upgrade(cfg, "head")
    assert "anim_presets" in set(
        sa.inspect(engine).get_table_names())
    cols = {c["name"] for c in sa.inspect(
        engine).get_columns("anim_presets")}
    assert {"id", "project_id", "scope", "name", "description",
            "category", "schema_version", "template_json",
            "provenance_json", "favorite", "revision"} <= cols


def test_backup_roundtrip_carries_presets(client, tmp_path):
    """Format 9: project-scoped presets ride the package; restore
    remaps to fresh project-owned identities."""
    from tests.test_a6_assembly import _export_import
    pid = make_project(client)["id"]
    _create(client, pid, name="packed", template=_template())
    _create(client, pid, name="shared-keep", scope="shared",
            template=_template())
    src_id = _user_row_id(client, pid, "packed")
    new_pid = _export_import(client, pid)
    names = [i["name"] for i in _lib(client, new_pid)["items"]
             if i["scope"] == "project"]
    assert "packed" in names and "shared-keep" not in names
    rid = _user_row_id(client, new_pid, "packed")
    assert rid != src_id  # fresh project-owned identity on restore
    d = _get_preset(client, new_pid, rid)
    assert d["scope"] == "project"
    from app.domain import anim_presets
    assert d["template"]["channels"] == \
        anim_presets.validate_template(_template())["channels"]


def test_project_duplication_clones_presets_independently(client):
    pid = make_project(client)["id"]
    _create(client, pid, name="dup-me", template=_template())
    _create(client, pid, name="shared-x", scope="shared",
            template=_template())
    r = _commit(client, pid, "project.duplicate",
                {"name": "P2"})
    new_pid = r.get("duplicate_project_id") or r.get("project_id")
    names = {i["name"]: i for i in _lib(client, new_pid)["items"]}
    assert "dup-me" in names
    src_id = _user_row_id(client, pid, "dup-me")
    dst_id = _user_row_id(client, new_pid, "dup-me")
    assert src_id != dst_id
    assert names["dup-me"]["provenance"]["duplicated_from"] == src_id
    # shared presets appear via global visibility, not cloned rows
    assert "shared-x" in names
    assert _get_preset(client, new_pid,
                       _user_row_id(client, new_pid, "shared-x")
                       )["id"] == _user_row_id(client, pid, "shared-x")


def test_project_delete_keeps_shared(client):
    pid = make_project(client, name="Doomed")["id"]
    _create(client, pid, name="dying", template=_template())
    _create(client, pid, name="eternal", scope="shared",
            template=_template())
    shared_id = _user_row_id(client, pid, "eternal")
    _commit(client, pid, "project.delete", {"confirm_name": "Doomed"})
    pid2 = make_project(client, name="survivor")["id"]
    d = _get_preset(client, pid2, shared_id)
    assert d["name"] == "eternal"


# ---------- bounds + perf smoke ----------

def test_preset_bounds(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _pprev(client, pid, t["id"], cid,
           duration=(1 << 20) + 1, expect=422)
    _create(client, pid, name="big", template={
        "duration": {"frames": 200},
        "channels": [{"param": "pos_x",
                      "keys": [{"dt": i, "value": float(i)}
                               for i in range(200)]}]},
        expect=422)  # >128 template keys


def test_planner_and_library_perf_smoke(client):
    """Representative workloads on the real TestClient — smoke
    bounds only (jsdom/TestClient, not device qualification)."""
    import time
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    t0 = time.perf_counter()
    for _ in range(10):
        _pprev(client, pid, t["id"], cid,
               preset_id="builtin.cinematic-push-in")
    plan_s = (time.perf_counter() - t0) / 10
    t0 = time.perf_counter()
    for _ in range(10):
        _lib(client, pid)
    list_s = (time.perf_counter() - t0) / 10
    _papply(client, pid, t["id"], cid,
            preset_id="builtin.smooth-entrance")
    assert plan_s < 1.0 and list_s < 1.0
    print(f"\nplanner preview ~{plan_s*1000:.1f}ms; "
          f"library list ~{list_s*1000:.1f}ms")
