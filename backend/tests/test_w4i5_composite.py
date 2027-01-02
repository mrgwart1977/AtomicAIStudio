"""AVEP-4-I5 — integrated compositing (composite/v1) tests.

Covers the authorized I5 surface: the composite/v1 contract
(8 separable blend modes + 5 track-matte modes), the clip-scoped
composite_layers store, governed timeline.composite.* commands
(pinned + undoable + transactional), EDL serialization + matte-source
pinning, render-plan admission (resolution + DAG), and the two-phase
filtergraph emission — including the structural single-consumer
invariant ffmpeg silently violates when a label fans out without an
explicit split (the defect class found by decoded-pixel verification).
"""
import re

import pytest

from app.domain import composite as COMP
from app.domain import composite_store as CS
from app.domain import timeline_export as tx
from tests.conftest import make_project
from tests.test_avep1_i3_animation_commands import _clip
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _detail, _tl, _video


def _set(client, pid, tid, cid, expect=200, **kw):
    return _commit(client, pid, "timeline.composite.set",
                   {"timeline_id": tid, "clip_id": cid, **kw},
                   expect=expect)


def _matte(client, pid, tid, cid, mode, sid=None, expect=200, **kw):
    return _commit(client, pid, "timeline.composite.matte",
                   {"timeline_id": tid, "clip_id": cid, "mode": mode,
                    "source_clip_id": sid, **kw}, expect=expect)


def _ops(client, pid, tid, cid, ops, expect=200, **kw):
    return _commit(client, pid, "timeline.composite.ops",
                   {"timeline_id": tid, "clip_id": cid,
                    "operations": ops, **kw}, expect=expect)


def _reset(client, pid, tid, cid, expect=200, **kw):
    return _commit(client, pid, "timeline.composite.reset",
                   {"timeline_id": tid, "clip_id": cid, **kw},
                   expect=expect)


def _layer(client, pid, tid, cid):
    c = next(c for c in _detail(client, pid, tid)["clips"]
             if c["id"] == cid)
    return (c.get("composite") or {}).get("layer")


def _edl(client, pid, tid):
    return client.get(
        f"/api/projects/{pid}/timelines/{tid}/edl?version=2").json()


def _tl_rev(client, pid, tid):
    return _detail(client, pid, tid)["revision"]


# ── contract ──────────────────────────────────────────────────────

def test_contract_accepts_all_8_blend_modes():
    for mode in COMP.BLEND_MODES:
        st = COMP.validate_layer_state(
            {"version": 1, "enabled": True, "blend_mode": mode,
             "locked": False,
             "matte": {"mode": "none", "source_clip_id": None}})
        assert st["blend_mode"] == mode
    assert len(COMP.BLEND_MODES) == 8
    assert set(COMP.BLEND_MODES) == {
        "normal", "multiply", "screen", "overlay", "darken",
        "lighten", "add", "difference"}


def test_contract_accepts_all_matte_modes():
    for mode in ("none", "alpha", "alpha_inv", "luma", "luma_inv"):
        st = COMP.validate_layer_state(
            {"version": 1, "matte": {"mode": mode,
                                     "source_clip_id": "x"}})
        assert st["matte"]["mode"] == mode
        if mode == "none":
            assert st["matte"]["source_clip_id"] is None


def test_contract_rejections():
    with pytest.raises(COMP.CompositeError):
        COMP.validate_layer_state({"version": 1, "blend_mode": "xor"})
    with pytest.raises(COMP.CompositeError):
        COMP.validate_layer_state({"version": 1, "bogus": 1})
    with pytest.raises(COMP.CompositeError):
        COMP.validate_layer_state(
            {"version": 1, "matte": {"mode": "bogus"}})
    with pytest.raises(COMP.CompositeError):
        COMP.validate_layer_state(
            {"version": 1, "matte": {"mode": "alpha"}})  # no source
    with pytest.raises(COMP.CompositeError):
        COMP.validate_layer_state({"version": 99})
    with pytest.raises(COMP.CompositeError):
        COMP.validate_layer_state({"version": 1, "enabled": "yes"})


def test_needs_core_analysis():
    off = {"enabled": False, "blend_mode": "multiply",
           "matte": {"mode": "luma", "source_clip_id": "x"}}
    assert not COMP.layer_needs_core(off)      # disabled = inert
    plain = {"enabled": True, "blend_mode": "normal",
             "matte": {"mode": "none", "source_clip_id": None}}
    assert not COMP.layer_needs_core(plain)    # neutral overlay
    assert COMP.layer_needs_core({**plain, "blend_mode": "screen"})
    assert COMP.layer_needs_core(
        {**plain, "matte": {"mode": "alpha", "source_clip_id": "s"}})


def test_matte_graph_checks():
    COMP.check_matte_graph({"a": "b", "b": "c"})          # chain ok
    with pytest.raises(COMP.CompositeError):
        COMP.check_matte_graph({"a": "b", "b": "a"})      # cycle
    with pytest.raises(COMP.CompositeError):
        COMP.check_matte_graph({"a": "a"})                # self-loop
    with pytest.raises(COMP.CompositeError):
        COMP.check_matte_reference("a", "a", {"a", "b"})  # self-ref
    with pytest.raises(COMP.CompositeError):
        COMP.check_matte_reference("a", "z", {"a", "b"})  # dangling
    COMP.check_matte_reference("a", "b", {"a", "b"})


# ── governed commands (real UCC path) ─────────────────────────────

def test_set_matte_reset_roundtrip(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    assert _layer(client, pid, t["id"], cid) is None

    _set(client, pid, t["id"], cid, blend_mode="multiply")
    st = _layer(client, pid, t["id"], cid)
    assert st["blend_mode"] == "multiply" and st["enabled"]
    assert st["matte"]["mode"] == "none"

    sid = _clip(client, pid, t["id"], sha="b1" * 32,
                name="m.mp4")
    _matte(client, pid, t["id"], cid, "luma", sid)
    st = _layer(client, pid, t["id"], cid)
    assert st["matte"] == {"mode": "luma", "source_clip_id": sid}

    _matte(client, pid, t["id"], cid, "none")
    st = _layer(client, pid, t["id"], cid)
    assert st["matte"]["mode"] == "none"

    _reset(client, pid, t["id"], cid)
    assert _layer(client, pid, t["id"], cid) is None


def test_command_refusals(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    # matte before set
    _matte(client, pid, t["id"], cid, "luma", cid, expect=422)
    # self-reference
    _set(client, pid, t["id"], cid)
    _matte(client, pid, t["id"], cid, "alpha", cid, expect=422)
    # dangling source
    _matte(client, pid, t["id"], cid, "alpha", "nope", expect=422)
    # unknown payload field / bad mode
    _matte(client, pid, t["id"], cid, "weird", "x", expect=422)
    _set(client, pid, t["id"], cid, blend_mode="xor", expect=422)
    # clip not on timeline
    _set(client, pid, t["id"], "nope", expect=404)


def test_cycle_refusal(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    a = _clip(client, pid, t["id"], sha="a1" * 32, name="a.mp4")
    b = _clip(client, pid, t["id"], sha="b2" * 32, name="b.mp4")
    _set(client, pid, t["id"], a)
    _set(client, pid, t["id"], b)
    _matte(client, pid, t["id"], a, "luma", b)
    _matte(client, pid, t["id"], b, "luma", a, expect=422)


def test_locked_refusal_and_unlock(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set(client, pid, t["id"], cid, blend_mode="screen", locked=True)
    _set(client, pid, t["id"], cid, blend_mode="add", expect=422)
    _matte(client, pid, t["id"], cid, "luma", "x", expect=422)
    _set(client, pid, t["id"], cid, locked=False)
    _set(client, pid, t["id"], cid, blend_mode="add")
    assert _layer(client, pid, t["id"], cid)["blend_mode"] == "add"


def test_stale_expected_timeline_pin_refused(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    p = _preview(client, pid, "timeline.composite.set",
                 {"timeline_id": t["id"], "clip_id": cid,
                  "blend_mode": "multiply"})
    rt = p["resolved_timeline"]
    _set(client, pid, t["id"], cid, enabled=True)  # intervening edit
    _commit(client, pid, "timeline.composite.set",
            {"timeline_id": t["id"], "clip_id": cid,
             "blend_mode": "multiply",
             "expected_timeline": rt}, expect=422)


def test_ops_batch_stages_then_commits(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _ops(client, pid, t["id"], cid, [
        {"op": "composite.blend", "clip_id": cid,
         "blend_mode": "add"}], expect=422)   # no layer yet
    _set(client, pid, t["id"], cid)
    r = _ops(client, pid, t["id"], cid, [
        {"op": "composite.blend", "clip_id": cid,
         "blend_mode": "difference"},
        {"op": "composite.enable", "clip_id": cid, "enabled": False}])
    st = _layer(client, pid, t["id"], cid)
    assert st["blend_mode"] == "difference" and not st["enabled"]
    # empty + malformed batches refuse
    _ops(client, pid, t["id"], cid, [], expect=422)
    _ops(client, pid, t["id"], cid, [{"op": "bogus"}], expect=422)


def test_undo_restores_no_layer(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set(client, pid, t["id"], cid, blend_mode="multiply")
    _commit(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    assert _layer(client, pid, t["id"], cid) is None
    _commit(client, pid, "timeline.redo", {"timeline_id": t["id"]})
    assert _layer(client, pid, t["id"], cid)["blend_mode"] == "multiply"


# ── EDL serialization + pinning ───────────────────────────────────

def test_edl_carries_composite_and_pins_source(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    src = _clip(client, pid, t["id"], sha="c3" * 32, name="src.mp4")
    lay = _clip(client, pid, t["id"], sha="d4" * 32, name="lay.mp4")
    _set(client, pid, t["id"], lay, blend_mode="overlay")
    _matte(client, pid, t["id"], lay, "alpha", src)
    edl = _edl(client, pid, t["id"])
    doc = {c["clip_id"]: c for c in edl["clips"]}
    assert doc[lay]["composite"]["layer"]["blend_mode"] == "overlay"
    assert doc[lay]["composite"]["layer"]["matte"][
        "source_clip_id"] == src
    pinned = edl["composite_sources"][src]
    assert pinned["clip_id"] == src
    assert pinned["sha256"] == doc[src]["sha256"]
    assert pinned["width"] == doc[src]["source"]["width"]


def test_edl_omits_when_disabled(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    src = _clip(client, pid, t["id"], sha="e5" * 32, name="s.mp4")
    lay = _clip(client, pid, t["id"], sha="f6" * 32, name="l.mp4")
    _set(client, pid, t["id"], lay)
    _matte(client, pid, t["id"], lay, "luma", src)
    _set(client, pid, t["id"], lay, enabled=False)
    edl = _edl(client, pid, t["id"])
    assert edl["composite_sources"] == {}


# ── render-plan admission + filtergraph ───────────────────────────

def _plan_edl(clips):
    return {"format": "ade-edl/2",
            "timebase": {"num": 24, "den": 1},
            "tracks": [
                {"id": "t0", "kind": "video", "position": 0,
                 "visible": True},
                {"id": "t1", "kind": "video", "position": 1,
                 "visible": True},
                {"id": "t2", "kind": "video", "position": 2,
                 "visible": False}],
            "clips": clips, "paths": {}, "camera_timeline": {}}


def _pc(cid, tid, composite=None):
    return {"clip_id": cid, "track_id": tid, "order": 0,
            "start_frames": 0,
            "timeline_frames": {"num": 48, "den": 1},
            "asset_id": "a", "version_id": "v", "sha256": cid,
            "in_frame": 0, "out_frame": 48, "composite": composite,
            "source": {"fps_num": 24, "fps_den": 1, "frames": 48,
                       "duration_s": 2.0, "width": 160, "height": 96,
                       "codec": "ffv1"}}


def _layer_of(blend="normal", mode="none", sid=None, enabled=True):
    return {"version": 1, "layer": {
        "version": 1, "enabled": enabled, "blend_mode": blend,
        "locked": False,
        "matte": {"mode": mode, "source_clip_id": sid}}}


def test_plan_pulls_hidden_matte_source():
    edl = _plan_edl([
        _pc("A", "t0"),
        _pc("B", "t1", composite=_layer_of("multiply", "luma", "C")),
        _pc("C", "t2")])
    probes = {c["clip_id"]: {"audio": [], "codec": "ffv1"}
              for c in edl["clips"]}
    plan = tx.composite_plan(edl, probes)
    assert len(plan["clips"]) == 2            # C stays uncomposited
    mc = plan["matte_clips"]
    assert len(mc) == 1 and mc[0]["clip_id"] == "C"
    assert mc[0]["matte_only"]


def test_plan_admission_refuses_bad_matte():
    edl = _plan_edl([
        _pc("A", "t0"),
        _pc("B", "t1", composite=_layer_of("multiply", "luma", "ZZZ"))])
    probes = {c["clip_id"]: {"audio": []} for c in edl["clips"]}
    with pytest.raises(Exception):
        tx.composite_plan(edl, probes)
    # cycle through committed docs also refuses
    edl2 = _plan_edl([
        _pc("A", "t0", composite=_layer_of("normal", "alpha", "B")),
        _pc("B", "t1", composite=_layer_of("normal", "alpha", "A"))])
    with pytest.raises(Exception):
        tx.composite_plan(edl2, {c["clip_id"]: {"audio": []}
                                 for c in edl2["clips"]})


def test_plan_disabled_layer_is_neutral():
    edl = _plan_edl([
        _pc("A", "t0"),
        _pc("B", "t1", composite=_layer_of("multiply", "luma", "C",
                                           enabled=False)),
        _pc("C", "t2")])
    probes = {c["clip_id"]: {"audio": []} for c in edl["clips"]}
    plan = tx.composite_plan(edl, probes)
    assert plan["matte_clips"] == []          # disabled = no matte


LABEL = re.compile(r"\[([^\[\]]+)\]")


def _label_consumers(graph: str) -> dict[str, int]:
    """Every produced label's consumer count — a label used as a
    filter INPUT more than once (or a produced label consumed zero
    times) is the silent-rebind defect ffmpeg does not flag.
    Statement shape: ``[in1][in2]filter=opts[out1][out2]`` — the
    leading label run is inputs, the trailing run is outputs."""
    produced: dict[str, int] = {}
    consumed: dict[str, int] = {}
    for stmt in graph.split(";"):
        stmt = stmt.strip()
        if not stmt:
            continue
        ins = re.match(r"^((\[[^\]]+\])+)", stmt)
        outs = re.search(r"((\[[^\]]+\])+)$", stmt)
        for lab in (LABEL.findall(ins.group(1)) if ins else []):
            consumed[lab] = consumed.get(lab, 0) + 1
        for lab in (LABEL.findall(outs.group(1)) if outs else []):
            produced[lab] = produced.get(lab, 0) + 1
    # the terminal program streams are -map outputs, not graph inputs
    for lab in ("v", "a", "vcam"):
        produced.pop(lab, None)
    return {lab: consumed.get(lab, 0) for lab in produced}


def test_argv_blend_core_shape_and_link_invariant():
    edl = _plan_edl([
        _pc("A", "t0"),
        _pc("B", "t1", composite=_layer_of("multiply", "luma", "C")),
        _pc("C", "t2")])
    probes = {c["clip_id"]: {"audio": [], "codec": "ffv1",
                            "width": 160, "height": 96}
              for c in edl["clips"]}
    paths = {"A": "/cas/a", "B": "/cas/b", "C": "/cas/c"}
    plan = tx.composite_plan(edl, probes)
    canvas = tx.composite_canvas(plan, "source", probes)
    argv, graph = tx.build_composite_argv(
        "ff", plan, paths, canvas, 23, "/o.mp4",
        script_path="/tmp/g.txt")
    assert "blend=all_mode='multiply'" in graph
    assert "alphamerge" in graph and "alphaextract" in graph
    assert "format=gray" in graph              # luma matte extract
    consumers = _label_consumers(graph)
    assert all(n == 1 for n in consumers.values()), \
        {k: n for k, n in consumers.items() if n != 1}


def test_argv_all_modes_emit_core():
    for mode in ("multiply", "screen", "overlay", "darken",
                 "lighten", "add", "difference"):
        edl = _plan_edl([
            _pc("A", "t0"),
            _pc("B", "t1", composite=_layer_of(mode)),
            _pc("C", "t2")])
        probes = {c["clip_id"]: {"audio": [], "codec": "ffv1",
                                "width": 160, "height": 96}
                  for c in edl["clips"]}
        paths = {c["clip_id"]: f"/cas/{c['clip_id']}"
                 for c in edl["clips"]}
        plan = tx.composite_plan(edl, probes)
        canvas = tx.composite_canvas(plan, "source", probes)
        argv, graph = tx.build_composite_argv(
            "ff", plan, paths, canvas, 23, "/o.mp4",
            script_path="/tmp/g.txt")
        ffm = COMP.BLEND_TO_FFMPEG[mode]
        assert f"blend=all_mode='{ffm}'" in graph
        consumers = _label_consumers(graph)
        assert all(n == 1 for n in consumers.values())


def test_argv_inert_when_no_composite():
    edl = _plan_edl([_pc("A", "t0"), _pc("B", "t1"), _pc("C", "t2")])
    probes = {c["clip_id"]: {"audio": [], "codec": "ffv1",
                            "width": 160, "height": 96}
              for c in edl["clips"]}
    paths = {c["clip_id"]: f"/cas/{c['clip_id']}" for c in edl["clips"]}
    plan = tx.composite_plan(edl, probes)
    assert plan["matte_clips"] == []
    canvas = tx.composite_canvas(plan, "source", probes)
    argv, graph = tx.build_composite_argv(
        "ff", plan, paths, canvas, 23, "/o.mp4",
        script_path="/tmp/g.txt")
    assert "blend=" not in graph and "alphamerge" not in graph
    # hidden-lane clip stays uncomposited; plain overlays only
    assert graph.count("overlay=x=") == 2


def test_argv_matted_normal_routes_through_core():
    # 'normal' + matte is NOT the legacy overlay path: the matted
    # layer composes through the rgb24 PD core (no yuv420p secondary
    # subsampling) — normal blend = exact source-over.
    edl = _plan_edl([
        _pc("A", "t0"),
        _pc("B", "t1", composite=_layer_of("normal", "alpha", "C")),
        _pc("C", "t2")])
    probes = {c["clip_id"]: {"audio": [], "codec": "ffv1",
                            "width": 160, "height": 96}
              for c in edl["clips"]}
    paths = {c["clip_id"]: f"/cas/{c['clip_id']}" for c in edl["clips"]}
    plan = tx.composite_plan(edl, probes)
    canvas = tx.composite_canvas(plan, "source", probes)
    argv, graph = tx.build_composite_argv(
        "ff", plan, paths, canvas, 23, "/o.mp4",
        script_path="/tmp/g.txt")
    assert "blend=all_mode='normal'" in graph
    assert "alphaextract[m" in graph          # alpha matte extract
    consumers = _label_consumers(graph)
    assert all(n == 1 for n in consumers.values())


def test_stage_subplan_carries_matte_source():
    edl = _plan_edl([
        _pc("A", "t0"),
        _pc("B", "t1", composite=_layer_of("multiply", "luma", "C")),
        _pc("C", "t2")])
    probes = {c["clip_id"]: {"audio": [], "codec": "ffv1",
                            "width": 160, "height": 96}
              for c in edl["clips"]}
    plan = tx.composite_plan(edl, probes)
    sub = tx.stage_subplan(plan, 0, 24)
    assert len(sub["matte_clips"]) == 1
    assert sub["matte_clips"][0]["matte_only"]
    assert sub["matte_clips"][0]["occ_end_frame"] == 24


# ── lifecycle ─────────────────────────────────────────────────────

def test_delete_clip_removes_layer(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    _set(client, pid, t["id"], cid, blend_mode="multiply")
    _commit(client, pid, "timeline.clip.remove",
            {"timeline_id": t["id"], "clip_id": cid})
    assert all(c["id"] != cid
               for c in _detail(client, pid, t["id"])["clips"])


def test_split_copies_layer_to_right(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])  # 72f clip
    _set(client, pid, t["id"], cid, blend_mode="screen")
    _commit(client, pid, "timeline.clip.split",
            {"timeline_id": t["id"], "clip_id": cid, "at_frame": 24})
    layers = [(c["id"], (c.get("composite") or {}).get("layer"))
              for c in _detail(client, pid, t["id"])["clips"]]
    active = [l for _, l in layers if l]
    assert len(active) == 2 and all(
        l["blend_mode"] == "screen" for l in active)


# ── backup roundtrip ──────────────────────────────────────────────

def test_backup_manifest_carries_composite(client):
    import json as _json
    from app.domain import backup
    assert backup.FORMAT_VERSION == 17
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    src = _clip(client, pid, t["id"], sha="a7" * 32, name="s.mp4")
    lay = _clip(client, pid, t["id"], sha="b8" * 32, name="l.mp4")
    _set(client, pid, t["id"], lay, blend_mode="difference")
    _matte(client, pid, t["id"], lay, "luma_inv", src)
    with client.app.state.session_factory() as s:
        from app.db.models import Project
        manifest, _files = backup.project_manifest(
            s, s.get(Project, pid))
    assert manifest["format_version"] == 17
    rows = manifest["entities"]["composite_layers"]
    assert len(rows) == 1
    row = rows[0]
    assert row["clip_id"] == lay and row["blend_mode"] == "difference"
    assert _json.loads(row["matte_json"])["source_clip_id"] == src
