"""AVEP-1-I2 — persistent animation + lifecycle integration tests.

Covers the authorized I2 work packages: durable ``anim_channels``
state (I2-A), trim/split/move/remove continuity (I2-B), clip/
timeline/project duplication (I2-C — the IA-R08 technical fix),
revision snapshot/restore (I2-D), backup/package round-trip (I2-E)
and validation/refusal at the persistence boundary.

Clip animation state is written through the internal
``anim_store.set_clip_animation`` service — the governed I3 command
surface calls it later; I2 proves the durable semantics. Clips come
from the real command path (insert/trim/split/move/remove) so every
lifecycle hook is exercised end-to-end.
"""
import json
import zipfile
from fractions import Fraction
from pathlib import Path

import pytest

from app.domain import anim_store
from app.domain.anim_store import AnimStoreError
from tests.conftest import make_project, wait_for_job
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _detail, _insert, _tl, _video

# ---------- helpers ----------

def _set_anim(client, clip_id, state):
    """Write a clip's animation state via the internal service."""
    from app.db.models import TimelineClip
    with client.app.state.session_factory() as s:
        clip = s.get(TimelineClip, clip_id)
        anim_store.set_clip_animation(s, clip, state)
        s.commit()


def _rows(client, clip_id):
    """Raw anim_channels rows for a clip: (id, param, domain, enabled,
    static, origin, keys-as-dicts)."""
    from app.db.models import AnimChannel
    with client.app.state.session_factory() as s:
        return sorted(
            [(r.id, r.param, r.time_domain, r.enabled, r.static_value,
              r.origin_tl_frames, json.loads(r.keys_json))
             for r in s.query(AnimChannel)
             .filter_by(clip_id=clip_id).all()],
            key=lambda r: r[1])


def _eval(client, clip_id, frame, tl_fps=(24, 1)):
    """Transform eval at a clip-local timeline frame."""
    from app.db.models import TimelineClip
    with client.app.state.session_factory() as s:
        clip = s.get(TimelineClip, clip_id)
        return anim_store.eval_clip_transform(
            s, clip, Fraction(*tl_fps), frame)


def _anim_of(clip_payload):
    return clip_payload["animation"]["channels"]


def _chan(channels, param):
    return next(c for c in channels if c["param"] == param)


def _kf_frames(ch):
    return [k["frame"] for k in ch["keys"]]


def _kf(ch, frame):
    return next(k for k in ch["keys"] if k["frame"] == frame)


def _anim_clip(client, pid, tid, *, sha="a0" * 32, name="anim.mp4"):
    """Insert a 72f@24 clip on a 24fps timeline (1:1 frame mapping)
    and give it a clip_local ramp channel + a static opacity channel
    + a source_content channel."""
    _insert(client, pid, tid, _video(client, pid, name, sha=sha))
    cid = _detail(client, pid, tid)["clips"][0]["id"]
    _set_anim(client, cid, {"channels": [
        {"id": "ch-pos", "param": "pos_x",
         "time_domain": "clip_local", "enabled": True,
         "origin_tl_frames": 0,
         "keys": [{"id": "k0", "frame": 0, "value": 0.0,
                   "interp": "linear"},
                  {"id": "k1", "frame": 24, "value": 24.0,
                   "interp": "linear"},
                  {"id": "k2", "frame": 48, "value": 0.0,
                   "interp": "linear"}]},
        {"id": "ch-op", "param": "opacity",
         "time_domain": "clip_local", "enabled": True,
         "static_value": 0.75, "origin_tl_frames": 0, "keys": []},
        {"id": "ch-rot", "param": "rotation_deg",
         "time_domain": "source_content", "enabled": True,
         "origin_tl_frames": 0,
         "keys": [{"id": "r0", "frame": 0, "value": 0.0,
                   "interp": "linear"},
                  {"id": "r1", "frame": 72, "value": 72.0,
                   "interp": "linear"}]},
    ]})
    return cid


# ---------- I2-A: persistence + validation + serialization ----------

def test_anim_persistence_roundtrip_and_api(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    # DB rows — three channels, canonical key order, stable ids.
    rows = _rows(client, cid)
    assert [(r[1], r[2]) for r in rows] == [
        ("opacity", "clip_local"), ("pos_x", "clip_local"),
        ("rotation_deg", "source_content")]
    pos = next(r for r in rows if r[1] == "pos_x")
    assert pos[0] == "ch-pos" and pos[5] == 0
    assert [k["id"] for k in pos[6]] == ["k0", "k1", "k2"]
    assert [k["frame"] for k in pos[6]] == [0, 24, 48]
    # API surface — the clip payload carries the persisted state.
    chans = _anim_of(_detail(client, pid, t["id"])["clips"][0])
    assert {c["param"] for c in chans} == {"pos_x", "opacity",
                                         "rotation_deg"}
    assert _chan(chans, "opacity")["static_value"] == 0.75
    # Eval: linear ramp + static + source_content mapping.
    out = _eval(client, cid, 12)
    assert out["pos_x"] == pytest.approx(12.0)
    assert out["opacity"] == 0.75
    assert out["rotation_deg"] == pytest.approx(12.0)
    assert out["scale_x"] == 1.0  # unanimated params stay neutral
    out = _eval(client, cid, 60)
    assert out["pos_x"] == 0.0            # clamped at last key
    assert out["rotation_deg"] == pytest.approx(60.0)


def test_anim_set_replaces_atomically(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _set_anim(client, cid, {"channels": [
        {"param": "scale_x", "static_value": 2.0, "keys": []}]})
    rows = _rows(client, cid)
    assert len(rows) == 1 and rows[0][1] == "scale_x"
    # Empty state clears — the unanimated clip is a plain row-free clip.
    _set_anim(client, cid, {"channels": []})
    assert _rows(client, cid) == []


_BAD_STATES = [
    ({"channels": [{"param": "bogus"}]}, "unknown parameter"),
    ({"channels": [{"param": "pos_x", "time_domain": "bogus"}]},
     "time_domain"),
    ({"channels": [{"param": "pos_x", "enabled": "yes"}]}, "boolean"),
    ({"channels": [{"param": "pos_x", "keys": "nope"}]}, "keys"),
    ({"channels": [{"param": "pos_x",
                    "keys": [{"frame": True, "value": 0}]}]}, "integer"),
    ({"channels": [{"param": "pos_x",
                    "keys": [{"frame": 1.5, "value": 0}]}]}, "integer"),
    ({"channels": [{"param": "pos_x",
                    "keys": [{"frame": -1, "value": 0}]}]}, ">= 0"),
    ({"channels": [{"param": "pos_x",
                    "keys": [{"frame": 5, "value": 0},
                             {"frame": 5, "value": 1}]}]}, "increasing"),
    ({"channels": [{"param": "pos_x",
                    "keys": [{"frame": 8, "value": 0},
                             {"frame": 3, "value": 1}]}]}, "increasing"),
    ({"channels": [{"param": "opacity",
                    "keys": [{"frame": 0, "value": 2.0}]}]}, "maximum"),
    ({"channels": [{"param": "pos_x",
                    "keys": [{"frame": 0, "value": float("nan")}]}]},
     "finite"),
    ({"channels": [{"param": "pos_x", "static_value": "x"}]}, "number"),
    ({"channels": [{"param": "pos_x"}, {"param": "pos_x"}]},
     "duplicate channel"),
    ({"channels": [{"id": "c1", "param": "pos_x"},
                   {"id": "c1", "param": "pos_y"}]},
     "duplicate channel id"),
    ({"channels": [{"param": "pos_x",
                    "keys": [{"id": "k", "frame": 0, "value": 0},
                             {"id": "k", "frame": 1, "value": 1}]}]},
     "duplicate keyframe id"),
    ({"channels": [{"param": p} for p in [
        "pos_x", "pos_y", "scale_x", "scale_y", "rotation_deg",
        "anchor_x", "anchor_y", "opacity", "pos_x"]]}, "at most"),
    ({"channels": [{"param": "pos_x", "keys": [
        {"frame": 0, "value": 0, "id": "k" * 90}]}]}, "too long"),
    ({"channels": [{"param": "pos_x", "origin_tl_frames": "x"}]},
     "origin_tl_frames"),
    ({"channels": [{"param": "pos_x", "origin_tl_frames": True}]},
     "origin_tl_frames"),
    ({"version": 99, "channels": []}, "version"),
    ({"version": "1", "channels": []}, "version"),
    ({"channels": {"pos_x": {}}}, "list"),
    ("not a state", "object"),
    ({"channels": [{"param": "pos_x",
                    "keys": [{"frame": 0, "value": 0},
                             {"frame": 0, "value": 0}]}]}, "increasing"),
]


@pytest.mark.parametrize("state,needle", _BAD_STATES)
def test_anim_validation_refusals(client, state, needle):
    """Malformed state is refused, never silently normalized — and a
    refused write leaves prior durable state untouched."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    _insert(client, pid, t["id"], _video(client, pid))
    cid = _detail(client, pid, t["id"])["clips"][0]["id"]
    _set_anim(client, cid, {"channels": [
        {"param": "pos_x", "keys": [{"frame": 0, "value": 1.0}]}]})
    with pytest.raises(AnimStoreError) as exc, client.app.state.session_factory() as s:
        from app.db.models import TimelineClip
        anim_store.set_clip_animation(
            s, s.get(TimelineClip, cid), state)
    assert needle in str(exc.value)
    # A refused write leaves the prior durable state untouched.
    assert [k["frame"] for k in _rows(client, cid)[0][6]] == [0]


def test_eval_clip_transform_refusals(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    _insert(client, pid, t["id"], _video(client, pid))
    cid = _detail(client, pid, t["id"])["clips"][0]["id"]
    for bad in (-1, 1.5, True, "x"):
        with pytest.raises(AnimStoreError):
            _eval(client, cid, bad)
    # empty clip → the canonical neutral set
    assert _eval(client, cid, 0) == {
        "pos_x": 0.0, "pos_y": 0.0, "scale_x": 1.0, "scale_y": 1.0,
        "rotation_deg": 0.0, "anchor_x": 0.5, "anchor_y": 0.5,
        "opacity": 1.0}


def test_anim_migration_upgrade_path(settings):
    """The additive step creates anim_channels on a genuine
    predecessor DB (0001's create_all means head-migrated DBs always
    have it — the real predecessor shape is simulated by dropping the
    table and stamping the old head)."""
    import sqlalchemy as sa
    from alembic import command as alembic_command
    from alembic.config import Config

    from app.db.session import create_engine_for
    from app.main import _alembic_script_location, run_migrations

    run_migrations(settings.db_url)
    engine = create_engine_for(settings.db_url)
    assert "anim_channels" in set(
        sa.inspect(engine).get_table_names())
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE anim_channels")
    cfg = Config()
    cfg.set_main_option("script_location",
                        str(_alembic_script_location()))
    cfg.set_main_option("sqlalchemy.url", settings.db_url)
    alembic_command.stamp(cfg, "0030_u4")
    assert "anim_channels" not in set(
        sa.inspect(engine).get_table_names())
    alembic_command.upgrade(cfg, "head")
    assert "anim_channels" in set(
        sa.inspect(engine).get_table_names())
    cols = {c["name"] for c in sa.inspect(
        engine).get_columns("anim_channels")}
    assert {"id", "project_id", "clip_id", "param", "time_domain",
            "enabled", "static_value", "origin_tl_frames", "keys_json",
            "created_at"} <= cols
    uqs = sa.inspect(engine).get_unique_constraints("anim_channels")
    assert any(set(u["column_names"]) == {"clip_id", "param"}
               for u in uqs)


# ---------- I2-B: lifecycle continuity ----------

def test_trim_keeps_animation_anchored_and_boundaries(client):
    """An in/out trim never rewrites stored keys: clip_local channels
    keep their clip-start anchor (IA-R02) and get boundary keys at the
    retained interval's edges; evaluation over the retained range is
    unchanged."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    # in-trim to source 24: extent shrinks to 48 tl frames; the
    # clip_local origin is unchanged — a boundary key lands at channel
    # frame 48 only if missing (it exists), and source_content keys
    # get [24, 72) edges: boundary at 24 already exists? no — channel
    # had keys at 0 and 72 → boundary at 24 and keeps 72.
    _commit(client, pid, "timeline.clip.trim",
            {"timeline_id": t["id"], "clip_id": cid, "in_frame": 24})
    pos = _chan(_anim_of(_detail(client, pid, t["id"])["clips"][0]),
                "pos_x")
    assert _kf_frames(pos) == [0, 24, 48]  # clip_local: nothing added
    rot = _chan(_anim_of(_detail(client, pid, t["id"])["clips"][0]),
                "rotation_deg")
    assert _kf_frames(rot) == [0, 24, 72]
    assert _kf(rot, 24)["value"] == pytest.approx(24.0)
    # Animation stays timeline-anchored: clip-local 0 still evals
    # channel frame 0 (IA-R02 — trim never rewrites coordinates).
    assert _eval(client, cid, 0)["pos_x"] == 0.0
    assert _eval(client, cid, 24)["pos_x"] == pytest.approx(24.0)
    # source_content re-anchors through the new in_frame: clip-local 0
    # now maps to source frame 24 → the value AT source 24.
    assert _eval(client, cid, 0)["rotation_deg"] == pytest.approx(24.0)


def test_trim_out_then_reexpand_recovers_curve(client):
    """Out-trim inserts the retained-edge boundary key; re-expanding
    restores the original curve exactly — no key is ever deleted."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    before = _eval(client, cid, 40)["pos_x"]
    _commit(client, pid, "timeline.clip.trim",
            {"timeline_id": t["id"], "clip_id": cid, "out_frame": 40})
    pos = _chan(_anim_of(_detail(client, pid, t["id"])["clips"][0]),
                "pos_x")
    # boundary at channel frame 40: the evaluated value at the cut
    assert _kf_frames(pos) == [0, 24, 40, 48]
    assert _kf(pos, 40)["value"] == pytest.approx(8.0)
    assert _eval(client, cid, 30)["pos_x"] == pytest.approx(18.0)
    # re-expand: full original curve returns (keys never deleted)
    _commit(client, pid, "timeline.clip.trim",
            {"timeline_id": t["id"], "clip_id": cid, "out_frame": 72})
    assert _eval(client, cid, 40)["pos_x"] == pytest.approx(before)
    assert _eval(client, cid, 60)["pos_x"] == 0.0


def test_split_continuity_negative_origin_no_rewrite(client):
    """Split: both fragments keep ALL stored keys plus the boundary
    key; the right fragment inherits the original coordinate space via
    a negative origin — no stored frame is rewritten (IA-R03)."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _commit(client, pid, "timeline.clip.split",
            {"timeline_id": t["id"], "clip_id": cid, "at_frame": 36})
    clips = _detail(client, pid, t["id"])["clips"]
    assert len(clips) == 2
    left, right = clips[0], clips[1]
    assert left["id"] == cid and right["start_frames"] == 36
    lc = _anim_of(left)
    rc = _anim_of(right)
    lpos, rpos = _chan(lc, "pos_x"), _chan(rc, "pos_x")
    # Left: original keys + boundary at 36 (channel frame of the cut).
    assert _kf_frames(lpos) == [0, 24, 36, 48]
    assert _kf(lpos, 36)["value"] == pytest.approx(12.0)
    # Original keys keep their identities; the inserted boundary key
    # gets a fresh stable id.
    assert [lpos["keys"][i]["id"] for i in (0, 1, 3)] == [
        "k0", "k1", "k2"]
    assert isinstance(lpos["keys"][2]["id"], str) \
        and lpos["keys"][2]["id"] not in {"k0", "k1", "k2"}
    assert lpos["id"] == "ch-pos" and lpos["origin_tl_frames"] == 0
    # Right: identical stored geometry, fresh identities, origin -36.
    assert _kf_frames(rpos) == [0, 24, 36, 48]
    assert _kf(rpos, 36)["value"] == pytest.approx(12.0)
    assert rpos["origin_tl_frames"] == -36
    assert rpos["id"] != lpos["id"]
    assert {k["id"] for k in rpos["keys"]}.isdisjoint(
        {k["id"] for k in lpos["keys"]})
    # source_content: same absolute frames on the right, origin 0.
    rrot = _chan(rc, "rotation_deg")
    assert _kf_frames(rrot) == [0, 36, 72]
    assert _kf(rrot, 36)["value"] == pytest.approx(36.0)
    assert rrot["origin_tl_frames"] == 0
    # Continuity: right fragment evals the SAME channel frames.
    assert _eval(client, left["id"], 30)["pos_x"] == pytest.approx(18.0)
    assert _eval(client, right["id"], 0)["pos_x"] == pytest.approx(12.0)
    assert _eval(client, right["id"], 12)["pos_x"] == 0.0
    # source_content on the right maps clip-local 0 → source 36.
    assert _eval(client, right["id"], 0)[
        "rotation_deg"] == pytest.approx(36.0)


def test_split_then_right_reexpand_preserves_curve(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _commit(client, pid, "timeline.clip.split",
            {"timeline_id": t["id"], "clip_id": cid, "at_frame": 36})
    right = _detail(client, pid, t["id"])["clips"][1]
    # Extend the right fragment's source range leftwards: the clip's
    # timeline start is anchored, the extent grows 36→52 — every stored
    # key survives and a boundary key is stamped at the new out edge
    # (channel frame 36+52=88, clamped to the last key's value 0.0).
    _commit(client, pid, "timeline.clip.trim",
            {"timeline_id": t["id"], "clip_id": right["id"],
             "in_frame": 20})
    rpos = _chan(_anim_of(_detail(client, pid, t["id"])["clips"][1]),
                 "pos_x")
    assert _kf_frames(rpos) == [0, 24, 36, 48, 88]
    assert _kf(rpos, 88)["value"] == pytest.approx(0.0)
    assert rpos["origin_tl_frames"] == -36
    assert _eval(client, right["id"], 0)["pos_x"] == pytest.approx(12.0)


def test_move_leaves_animation_rows_untouched(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    before = _rows(client, cid)
    _commit(client, pid, "timeline.clip.move",
            {"timeline_id": t["id"], "clip_id": cid, "start_frames": 24})
    assert _detail(client, pid, t["id"])["clips"][0][
        "start_frames"] == 24
    # Byte-identical persisted state — keys + origin are clip-local.
    assert _rows(client, cid) == before
    assert _eval(client, cid, 12)["pos_x"] == pytest.approx(12.0)


def test_remove_clip_removes_animation_rows(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _insert(client, pid, t["id"], _video(client, pid, "b.mp4",
                                          sha="b1" * 32))
    _commit(client, pid, "timeline.clip.remove",
            {"timeline_id": t["id"], "clip_id": cid})
    assert _rows(client, cid) == []
    assert len(_detail(client, pid, t["id"])["clips"]) == 1


def test_clip_duplicate_copies_animation_new_identities(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _commit(client, pid, "timeline.clip.duplicate",
            {"timeline_id": t["id"], "clip_id": cid})
    clips = _detail(client, pid, t["id"])["clips"]
    assert len(clips) == 2
    orig, dup = clips
    assert dup["id"] != cid and dup["start_frames"] == 72
    oc, dc = _anim_of(orig), _anim_of(dup)
    assert {c["param"] for c in oc} == {c["param"] for c in dc}
    for param in ("pos_x", "opacity", "rotation_deg"):
        o, d = _chan(oc, param), _chan(dc, param)
        assert d["id"] != o["id"]
        assert d["origin_tl_frames"] == o["origin_tl_frames"]
        assert d["static_value"] == o["static_value"]
        assert [(k["frame"], k["value"], k["interp"])
                for k in d["keys"]] == [
            (k["frame"], k["value"], k["interp"]) for k in o["keys"]]
        assert {k["id"] for k in d["keys"]}.isdisjoint(
            {k["id"] for k in o["keys"]})
    assert _eval(client, dup["id"], 12)["pos_x"] == pytest.approx(12.0)


def test_clip_duplicate_refusals(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    _insert(client, pid, t["id"], _video(client, pid))
    cid = _detail(client, pid, t["id"])["clips"][0]["id"]
    r = _commit(client, pid, "timeline.clip.duplicate",
                {"timeline_id": t["id"], "clip_id": "nope"},
                expect=404)
    p = _preview(client, pid, "timeline.clip.duplicate",
                 {"timeline_id": t["id"], "clip_id": cid})
    assert p["summary"] == "Duplicate clip"
    _commit(client, pid, "timeline.archive",
            {"timeline_id": t["id"]})
    r = _commit(client, pid, "timeline.clip.duplicate",
                {"timeline_id": t["id"], "clip_id": cid}, expect=422)
    assert "archived" in r.text


# ---------- I2-C: timeline + project duplication ----------

def test_timeline_duplicate_copies_animation(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    _commit(client, pid, "timeline.duplicate",
            {"timeline_id": t["id"], "name": "Cut 2"})
    tls = client.get(f"/api/projects/{pid}/timelines").json()
    t2 = next(x for x in tls if x["name"] == "Cut 2")
    d2 = _detail(client, pid, t2["id"])
    assert len(d2["clips"]) == 1
    dup = d2["clips"][0]
    assert dup["id"] != cid
    oc = _anim_of(_detail(client, pid, t["id"])["clips"][0])
    dc = _anim_of(dup)
    assert {c["param"] for c in oc} == {c["param"] for c in dc}
    o, d = _chan(oc, "pos_x"), _chan(dc, "pos_x")
    assert d["id"] != o["id"] and d["origin_tl_frames"] == 0
    assert [(k["frame"], k["value"]) for k in d["keys"]] == [
        (k["frame"], k["value"]) for k in o["keys"]]
    assert {k["id"] for k in d["keys"]}.isdisjoint(
        {k["id"] for k in o["keys"]})
    assert _eval(client, dup["id"], 12)["pos_x"] == pytest.approx(12.0)


def test_project_duplicate_carries_timelines_and_animation(client):
    """IA-R08 technical correction: project.duplicate clones the
    timeline subtree — timelines, tracks, clips, crossfades and
    anim_channels — with every reference remapped into the cloned
    asset/storyboard graph."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    r = _commit(client, pid, "project.duplicate", {"name": "Copy"})
    new_pid = r["duplicate_project_id"]
    tls = client.get(f"/api/projects/{new_pid}/timelines").json()
    assert len(tls) == 1 and tls[0]["id"] != t["id"]
    assert tls[0]["name"] == t["name"]
    d = _detail(client, new_pid, tls[0]["id"])
    assert len(d["tracks"]) == 1 and len(d["clips"]) == 1
    dc = d["clips"][0]
    assert dc["id"] != cid
    # Clip source references remap into the CLONED asset graph.
    src_assets = client.get(f"/api/projects/{pid}/assets").json()
    dst_assets = client.get(
        f"/api/projects/{new_pid}/assets").json()
    dst_ids = {a["id"] for a in dst_assets["items"]}
    src_ids = {a["id"] for a in src_assets["items"]}
    assert dc["source_asset_id"] in dst_ids
    assert dc["source_asset_id"] not in src_ids
    orig_clip = _detail(client, pid, t["id"])["clips"][0]
    assert dc["source_version_id"] != orig_clip["source_version_id"]
    assert dc["source_sha256"] == orig_clip["source_sha256"]
    # Animation rows exist with new identities, identical geometry.
    dc_chans = _anim_of(dc)
    assert {c["param"] for c in dc_chans} == {"pos_x", "opacity",
                                            "rotation_deg"}
    dp = _chan(dc_chans, "pos_x")
    assert dp["id"] != "ch-pos"
    assert [k["frame"] for k in dp["keys"]] == [0, 24, 48]
    assert {k["id"] for k in dp["keys"]}.isdisjoint({"k0", "k1", "k2"})
    assert _eval(client, dc["id"], 12)["pos_x"] == pytest.approx(12.0)
    # Original project untouched.
    assert [r[0] for r in _rows(client, cid)] == [
        "ch-op", "ch-pos", "ch-rot"]


def test_project_duplicate_cloned_timeline_has_revision(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    _anim_clip(client, pid, t["id"])
    r = _commit(client, pid, "project.duplicate", {})
    new_pid = r["duplicate_project_id"]
    ntl = client.get(f"/api/projects/{new_pid}/timelines").json()[0]
    revs = client.get(
        f"/api/projects/{new_pid}/timelines/{ntl['id']}/revisions"
    ).json()
    assert len(revs) == 1
    # The snapshot records the cloned clip WITH its animation state.
    from app.db.models import EntityRevision
    with client.app.state.session_factory() as s:
        rev = s.query(EntityRevision).filter_by(
            entity_type="timeline", entity_id=ntl["id"]).first()
        snap = rev.snapshot_json
    assert len(snap["clips"]) == 1
    assert _kf_frames(_chan(snap["clips"][0]["anim"]["channels"],
                            "pos_x")) == [0, 24, 48]


# ---------- I2-D: revision snapshots + restoration ----------

def test_revert_restores_animation_state(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    # A command-committed revision embeds the persisted anim state in
    # its snapshot (the move bumps the revision after rows exist).
    _commit(client, pid, "timeline.clip.move",
            {"timeline_id": t["id"], "clip_id": cid,
             "start_frames": 24})
    rev_animated = _detail(client, pid, t["id"])["revision"]
    # Mutate the animation (still inside durable state, no command).
    _set_anim(client, cid, {"channels": []})
    assert _rows(client, cid) == []
    _commit(client, pid, "timeline.revert",
            {"timeline_id": t["id"], "to_revision": rev_animated})
    rows = _rows(client, cid)
    assert [(r[0], r[1]) for r in rows] == [
        ("ch-op", "opacity"), ("ch-pos", "pos_x"),
        ("ch-rot", "rotation_deg")]
    assert _eval(client, cid, 12)["pos_x"] == pytest.approx(12.0)


def test_revert_to_pre_anim_revision_removes_animation(client):
    """A snapshot that predates animation restores the empty state —
    reverting to an unanimated revision removes animation."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    _insert(client, pid, t["id"], _video(client, pid))
    cid = _detail(client, pid, t["id"])["clips"][0]["id"]
    rev_unanimated = _detail(client, pid, t["id"])["revision"]
    _set_anim(client, cid, {"channels": [
        {"param": "pos_x", "keys": [{"frame": 0, "value": 3.0}]}]})
    _commit(client, pid, "timeline.revert",
            {"timeline_id": t["id"], "to_revision": rev_unanimated})
    assert _rows(client, cid) == []


def test_undo_redo_restore_animation(client):
    """Undo of a split removes the right fragment's rows AND restores
    the left's pre-split key set exactly (boundary key gone)."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    # Undo restores the PRE-split revision snapshot — it must be one
    # written while the anim rows exist, so commit a no-op-for-anim
    # move first (the anim rows are set after the insert command's
    # snapshot was taken).
    _commit(client, pid, "timeline.clip.move",
            {"timeline_id": t["id"], "clip_id": cid,
             "start_frames": 24})
    _commit(client, pid, "timeline.clip.split",
            {"timeline_id": t["id"], "clip_id": cid, "at_frame": 60})
    assert len(_detail(client, pid, t["id"])["clips"]) == 2
    _commit(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    clips = _detail(client, pid, t["id"])["clips"]
    assert len(clips) == 1 and clips[0]["id"] == cid
    pos = _chan(_anim_of(clips[0]), "pos_x")
    assert _kf_frames(pos) == [0, 24, 48]  # boundary key gone
    assert [k["id"] for k in pos["keys"]] == ["k0", "k1", "k2"]
    _commit(client, pid, "timeline.redo", {"timeline_id": t["id"]})
    clips = _detail(client, pid, t["id"])["clips"]
    assert len(clips) == 2
    rpos = _chan(_anim_of(clips[1]), "pos_x")
    assert rpos["origin_tl_frames"] == -36
    assert _kf(rpos, 36)["value"] == pytest.approx(12.0)


def test_revision_snapshot_embeds_animation(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    # Commit a command so the newest revision snapshot was written
    # while the anim rows exist.
    _commit(client, pid, "timeline.clip.move",
            {"timeline_id": t["id"], "clip_id": cid,
             "start_frames": 24})
    from app.db.models import EntityRevision
    with client.app.state.session_factory() as s:
        rev = s.query(EntityRevision).filter_by(
            entity_type="timeline", entity_id=t["id"]
        ).order_by(EntityRevision.revision.desc()).first()
    snap_clip = next(c for c in rev.snapshot_json["clips"]
                     if c["id"] == cid)
    anim = snap_clip["anim"]
    assert anim["version"] == 1
    assert {c["param"] for c in anim["channels"]} == {
        "pos_x", "opacity", "rotation_deg"}
    assert _chan(anim["channels"], "pos_x")[
        "origin_tl_frames"] == 0


# ---------- I2-E: backup + project package ----------

def _anim_clip_with_blob(client, pid, tid, tmp_path):
    """Like _anim_clip but with a REAL blob on disk — export packs
    ready AssetFiles by streaming the bytes and import re-verifies the
    sha256, so a package test needs bytes that hash to the row's sha."""
    import hashlib
    payload = b"v" * 100  # _video hardcodes byte_size=100
    sha = hashlib.sha256(payload).hexdigest()
    cid = _anim_clip(client, pid, tid, sha=sha)
    blob = tmp_path / "data" / "blobs" / sha[:2] / "v"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(payload)
    return cid


def _export_pkg(client, pid, tmp_path):
    r = _commit(client, pid, "backup.export", {"kind": "backup"})
    job = wait_for_job(client, pid, r["job_id"])
    assert job["status"] == "succeeded", job.get("error") or job
    return Path(job["result_json"]["package_path"])


def _import_pkg(client, pkg):
    r = client.post("/api/packages/import",
                    json={"package_path": str(pkg)})
    assert r.status_code == 200, r.text
    job = wait_for_job(client, r.json()["project_id"], r.json()["job_id"])
    assert job["status"] == "succeeded", job.get("error") or job
    return job["result_json"]["project_id"]


def test_backup_roundtrip_carries_animation(client, tmp_path):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip_with_blob(client, pid, t["id"], tmp_path)
    pkg = _export_pkg(client, pid, tmp_path)
    with zipfile.ZipFile(pkg) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["format_version"] == 16  # I4/I1/I2/I3 + AVEP-4-I1/I2/I3 — anim_presets + spatial + templates + cameras + follows + tracking + masks + tracking-cameras
    anim_rows = manifest["entities"]["anim_channels"]
    assert len(anim_rows) == 3
    assert {r["param"] for r in anim_rows} == {
        "pos_x", "opacity", "rotation_deg"}
    # Every packaged channel references the packaged clip id.
    clip_ids = {c["id"] for c in
                manifest["entities"]["timeline_clips"]}
    assert {r["clip_id"] for r in anim_rows} <= clip_ids

    new_pid = _import_pkg(client, pkg)
    tls = client.get(f"/api/projects/{new_pid}/timelines").json()
    assert len(tls) == 1
    d = _detail(client, new_pid, tls[0]["id"])
    dc = d["clips"][0]
    assert dc["id"] != cid
    chans = _anim_of(dc)
    assert {c["param"] for c in chans} == {"pos_x", "opacity",
                                         "rotation_deg"}
    dp = _chan(chans, "pos_x")
    # Identity-creating import: new channel + key ids, same geometry.
    assert dp["id"] != "ch-pos"
    assert [k["frame"] for k in dp["keys"]] == [0, 24, 48]
    assert [k["value"] for k in dp["keys"]] == [0.0, 24.0, 0.0]
    assert _eval(client, dc["id"], 12)["pos_x"] == pytest.approx(12.0)


def test_backup_import_v7_package_no_anim(client, tmp_path):
    """A pre-v8 package restores with no animation rows — the missing
    section is an empty state, not a refusal."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    _anim_clip_with_blob(client, pid, t["id"], tmp_path)
    pkg = _export_pkg(client, pid, tmp_path)
    old = tmp_path / "v7.atomicpkg"
    with zipfile.ZipFile(pkg) as zin:
        manifest = json.loads(zin.read("manifest.json"))
        manifest["format_version"] = 7
        manifest["entities"].pop("anim_channels", None)
        with zipfile.ZipFile(old, "w", zipfile.ZIP_DEFLATED) as zout:
            zout.writestr("manifest.json", json.dumps(manifest))
            for n in zin.namelist():
                if n.startswith("files/"):
                    zout.writestr(n, zin.read(n))
    new_pid = _import_pkg(client, old)
    tls = client.get(f"/api/projects/{new_pid}/timelines").json()
    d = _detail(client, new_pid, tls[0]["id"])
    assert d["clips"][0]["animation"]["channels"] == []


# ---------- serialization ----------

def test_edl_v2_includes_animation_deterministic(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _anim_clip(client, pid, t["id"])
    url = f"/api/projects/{pid}/timelines/{t['id']}/edl?version=2"
    e1 = client.get(url).json()
    e2 = client.get(url).json()
    assert e1 == e2  # deterministic serialization (IA-R05)
    c = next(c for c in e1["clips"] if c["clip_id"] == cid)
    assert "animation" in c
    assert {ch["param"] for ch in c["animation"]["channels"]} == {
        "pos_x", "opacity", "rotation_deg"}
    assert _chan(c["animation"]["channels"], "pos_x")[
        "origin_tl_frames"] == 0
