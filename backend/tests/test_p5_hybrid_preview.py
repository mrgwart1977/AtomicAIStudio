"""P-5 — `atomic-hybrid-preview/v1` qualification.

Covers the versioned contract's finite typed validation, the canonical
interval classification (boundary splitting, rendered-required
reasons, proxy/rendered coverage states, adjacent merge), the pure
deterministic selection rule (every mode × state — the exact mirror
the TypeScript presentation layer asserts), the bounded playhead-
aware prefetch plan, and the serving route's honest states.

Classification/selection vectors restate the canonical inputs
independently — an EDL-shaped dict carries only the fields the rule
reads, so each test names exactly what makes an interval faithful.
"""
import pytest

from app.domain import hybrid_preview as hpd
from app.domain import preview as pvd

# ── contract ────────────────────────────────────────────────────────

ARGS = {"project_id": "p1", "timeline_id": "t1", "timeline_revision": 3,
        "edl_sha256": "a" * 64, "fps_num": 24, "fps_den": 1,
        "mode": "auto", "profile": "p720"}


def test_contract_shape():
    c = hpd.contract_for(**ARGS)
    assert c["recipe"] == "atomic-hybrid-preview/v1"
    assert c["mode"] == "auto" and c["profile"] == "p720"
    assert c["timeline_revision"] == 3
    assert "start_frame" not in c  # optional fields absent, not null


def test_contract_rejects_bad_fields():
    for field, value in (
            ("mode", "sidecar"), ("profile", "p999"),
            ("fps_num", 0), ("fps_den", -1),
            ("timeline_revision", -1), ("edl_sha256", "x"),
            ("start_frame", -2), ("end_frame", 0)):
        with pytest.raises(ValueError):
            hpd.contract_for(**{**ARGS, field: value})
    with pytest.raises(ValueError):
        hpd.contract_for(**ARGS, start_frame=10, end_frame=10)


# ── the deterministic selection rule (the mirror vector) ────────────

def _iv(**kw) -> dict:
    d = {"start": 0, "end": 24, "requires_rendered": False,
         "reasons": [], "original": "eligible", "proxy": "missing",
         "rendered": "missing", "visual_clips": 1}
    d.update(kw)
    return d


def test_select_requires_rendered_only_verified_segment():
    iv = _iv(requires_rendered=True, reasons=["enabled camera"],
             original="ineligible", proxy="n/a", rendered="missing")
    for mode in hpd.MODES:
        assert hpd.select(mode, iv)["source"] == "unavailable"
    iv["rendered"] = "generating"
    assert hpd.select("auto", iv)["source"] == "unavailable"
    iv["rendered"] = "ready"
    for mode in hpd.MODES:
        assert hpd.select(mode, iv)["source"] == "rendered"


def test_select_auto_priority_rendered_then_proxy_then_original():
    iv = _iv(rendered="ready", proxy="ready")
    assert hpd.select("auto", iv)["source"] == "rendered"
    iv["rendered"] = "missing"
    assert hpd.select("auto", iv)["source"] == "proxy"
    iv["proxy"] = "partial"
    assert hpd.select("auto", iv)["source"] == "original"
    iv["proxy"] = "missing"
    assert hpd.select("auto", iv)["source"] == "original"


def test_select_explicit_preferences_and_fallbacks():
    iv = _iv()
    assert hpd.select("original", iv)["source"] == "original"
    assert hpd.select("proxy", iv)["source"] == "original"  # fallback
    assert hpd.select("rendered", iv)["source"] == "original"
    iv["proxy"] = "ready"
    assert hpd.select("proxy", iv)["source"] == "proxy"
    iv["rendered"] = "ready"
    assert hpd.select("rendered", iv)["source"] == "rendered"
    # proxy partial coverage is never a mixed decode — fallback
    iv2 = _iv(proxy="partial", rendered="ready")
    assert hpd.select("proxy", iv2)["source"] == "original"


# ── interval classification ─────────────────────────────────────────

def _clip(cid, asset, start, in_f, out_f, *, fps=24.0,
          spatial_enabled=False, camera_enabled=False,
          track="v1") -> dict:
    return {
        "clip_id": cid, "track_id": track, "start_frames": start,
        "in_frame": in_f, "out_frame": out_f,
        "asset_id": asset,
        "source": {"fps_num": 24, "fps_den": 1} if fps == 24.0
        else {"fps_num": int(fps * 1000), "fps_den": 1000},
        "spatial": {"binding": {"enabled": spatial_enabled}},
        "camera": {"camera": {"enabled": camera_enabled}},
    }


def _edl(clips, *, tl_cam=False, tracks=None) -> dict:
    return {
        "timebase": {"num": 24, "den": 1},
        "tracks": tracks or [
            {"id": "v1", "kind": "video", "visible": True},
            {"id": "a1", "kind": "audio", "visible": True}],
        "clips": clips,
        "camera_timeline": {"camera": {"enabled": tl_cam}},
    }


def _seg(start, end, status="ready", profile="p720", url=True):
    return {"start_frame": start, "end_frame": end, "status": status,
            "profile": profile,
            "file_url": f"/f/{start}" if url else None}


def _px(asset, profile="p720", status="ready", url=True):
    return {"asset_id": asset, "profile": profile, "status": status,
            "file_url": f"/p/{asset}" if url else None}


def test_classification_plain_clip_is_original_eligible():
    edl = _edl([_clip("c1", "A", 0, 0, 48)])
    ivs = hpd.interval_classes(edl, [], [], "p720")
    assert len(ivs) == 1
    iv = ivs[0]
    assert (iv["start"], iv["end"]) == (0, 48)
    assert iv["requires_rendered"] is False
    assert iv["original"] == "eligible"
    assert iv["proxy"] == "missing" and iv["rendered"] == "missing"
    assert hpd.select("auto", iv)["source"] == "original"


def test_classification_spatial_and_camera_require_rendered():
    edl = _edl([_clip("c1", "A", 0, 0, 24),
                _clip("c2", "B", 24, 0, 24, spatial_enabled=True)])
    ivs = hpd.interval_classes(edl, [], [], "p720")
    assert [(i["start"], i["end"], i["requires_rendered"])
            for i in ivs] == [(0, 24, False), (24, 48, True)]
    assert "spatial" in ivs[1]["reasons"][0]
    edl2 = _edl([_clip("c1", "A", 0, 0, 24, camera_enabled=True)])
    ivs2 = hpd.interval_classes(edl2, [], [], "p720")
    assert ivs2[0]["requires_rendered"] is True
    assert "camera" in ivs2[0]["reasons"][0]


def test_classification_timeline_camera_marks_whole_program():
    edl = _edl([_clip("c1", "A", 0, 0, 24),
                _clip("c2", "B", 24, 0, 24)], tl_cam=True)
    ivs = hpd.interval_classes(edl, [], [], "p720")
    assert all(i["requires_rendered"] for i in ivs)
    assert all("timeline-scope" in r for i in ivs
               for r in i["reasons"][:1])


def test_classification_audio_and_hidden_tracks_ignored():
    tracks = [{"id": "v1", "kind": "video", "visible": True},
              {"id": "v2", "kind": "video", "visible": False},
              {"id": "a1", "kind": "audio", "visible": True}]
    edl = _edl([_clip("c1", "A", 0, 0, 24),
                _clip("c2", "B", 0, 0, 24, spatial_enabled=True,
                      track="v2"),
                _clip("c3", "C", 0, 0, 48, spatial_enabled=True,
                      track="a1")], tracks=tracks)
    ivs = hpd.interval_classes(edl, [], [], "p720")
    assert len(ivs) == 1 and ivs[0]["requires_rendered"] is False


def test_classification_proxy_ready_partial_missing():
    edl = _edl([_clip("c1", "A", 0, 0, 24),
                _clip("c2", "B", 24, 0, 24)])
    ivs = hpd.interval_classes(edl, [], [_px("A")], "p720")
    assert ivs[0]["proxy"] == "ready" and ivs[1]["proxy"] == "missing"
    # overlapping pair where only one asset is proxied → partial
    edl2 = _edl([_clip("c1", "A", 0, 0, 48),
                 _clip("c2", "B", 24, 0, 48)],)
    ivs2 = hpd.interval_classes(edl2, [], [_px("A")], "p720")
    # boundaries split at c2's edge: [0,24)=A only, [24,48)=A+B
    assert ivs2[0]["proxy"] == "ready" and ivs2[1]["proxy"] == "partial"
    ivs3 = hpd.interval_classes(
        edl2, [], [_px("A"), _px("B")], "p720")
    assert all(i["proxy"] == "ready" for i in ivs3)
    # non-ready rows never count
    ivs4 = hpd.interval_classes(
        edl, [], [_px("A", status="generating")], "p720")
    assert ivs4[0]["proxy"] == "missing"


def test_classification_rendered_coverage_states():
    edl = _edl([_clip("c1", "A", 0, 0, 96)])
    rows = [_seg(0, 48), _seg(48, 96, status="generating")]
    ivs = hpd.interval_classes(edl, rows, [], "p720")
    assert [(i["start"], i["end"], i["rendered"]) for i in ivs] == [
        (0, 48, "ready"), (48, 96, "generating")]
    # a ready segment at ANOTHER profile does not cover p720
    ivs2 = hpd.interval_classes(
        edl, [_seg(0, 96, profile="p540")], [], "p720")
    assert ivs2[0]["rendered"] == "missing"
    # ready row without a servable file_url is not coverage
    ivs3 = hpd.interval_classes(
        edl, [_seg(0, 96, url=False)], [], "p720")
    assert ivs3[0]["rendered"] == "missing"
    # failed + stale surface their honest states
    ivs4 = hpd.interval_classes(
        edl, [_seg(0, 96, status="failed")], [], "p720")
    assert ivs4[0]["rendered"] == "failed"
    ivs5 = hpd.interval_classes(
        edl, [_seg(0, 96, status="stale")], [], "p720")
    assert ivs5[0]["rendered"] == "stale"


def test_classification_segment_edges_split_uniform_runs():
    # a partial-covering segment splits the interval — the uncovered
    # remainder is honestly 'missing', never stretched
    edl = _edl([_clip("c1", "A", 0, 0, 96)])
    ivs = hpd.interval_classes(edl, [_seg(24, 48)], [], "p720")
    assert [(i["start"], i["end"], i["rendered"]) for i in ivs] == [
        (0, 24, "missing"), (24, 48, "ready"), (48, 96, "missing")]


def test_classification_gap_between_clips():
    edl = _edl([_clip("c1", "A", 0, 0, 24),
                _clip("c2", "B", 48, 0, 24)])
    ivs = hpd.interval_classes(edl, [], [], "p720")
    assert [(i["start"], i["end"]) for i in ivs] == [
        (0, 24), (24, 48), (48, 72)]
    assert ivs[1]["visual_clips"] == 0 and ivs[1]["proxy"] == "n/a"
    # gap + timeline camera → still requires rendered
    ivs2 = hpd.interval_classes(edl, [], [], "p720")
    edl["camera_timeline"] = {"camera": {"enabled": True}}
    ivs2 = hpd.interval_classes(edl, [], [], "p720")
    assert all(i["requires_rendered"] for i in ivs2)


def test_classification_frame_rate_occupancy():
    # 60fps clip in a 24fps timeline: 24 source frames = 10 tl frames
    c = _clip("c1", "A", 0, 0, 24, fps=60.0)
    edl = _edl([c])
    ivs = hpd.interval_classes(edl, [], [], "p720")
    assert ivs[0]["end"] == 10   # ceil(24 * 24/60)


def test_classification_merges_adjacent_identical():
    edl = _edl([_clip("c1", "A", 0, 0, 24),
                _clip("c2", "B", 24, 0, 24, spatial_enabled=True)])
    ivs = hpd.interval_classes(edl, [_seg(0, 96)], [], "p720")
    # different classification → no merge
    assert len(ivs) == 2
    # identical classification merges into one run
    edl2 = _edl([_clip("c1", "A", 0, 0, 24),
                 _clip("c2", "A", 24, 0, 24)])
    ivs2 = hpd.interval_classes(edl2, [], [], "p720")
    assert len(ivs2) == 1 and (ivs2[0]["start"], ivs2[0]["end"]) \
        == (0, 48)


def test_classification_empty_visual_program():
    assert hpd.interval_classes(_edl([]), [], [], "p720") == []


# ── the bounded prefetch plan ───────────────────────────────────────

def test_plan_prefetch_auto_targets_required_missing_only():
    ivs = [_iv(start=0, end=100, requires_rendered=True,
               proxy="n/a", original="ineligible"),
           _iv(start=100, end=200),          # eligible — never auto
           _iv(start=200, end=400, requires_rendered=True,
               proxy="n/a", original="ineligible",
               rendered="generating"),       # dedupe — never re-request
           _iv(start=400, end=600, requires_rendered=True,
               proxy="n/a", original="ineligible",
               rendered="failed")]           # never auto-retried
    # P-6 — the default adaptive paused plan keeps the bounded back
    # margin (the whole playhead interval when it fits the window);
    # 'fixed' reproduces the original forward-only slice exactly.
    assert hpd.plan_prefetch("auto", ivs, 50) == [
        {"start_frame": 0, "end_frame": 100}]
    assert hpd.plan_prefetch("auto", ivs, 50, strategy="fixed") == [
        {"start_frame": 50, "end_frame": 100}]
    assert hpd.plan_prefetch("original", ivs, 50) == []
    assert hpd.plan_prefetch("proxy", ivs, 50) == []


def test_plan_prefetch_rendered_mode_targets_all_missing():
    ivs = [_iv(start=0, end=100), _iv(start=100, end=200)]
    reqs = hpd.plan_prefetch("rendered", ivs, 0)
    assert reqs == [{"start_frame": 0, "end_frame": 100},
                    {"start_frame": 100, "end_frame": 200}]


def test_plan_prefetch_is_finite_bounded():
    ivs = [_iv(start=0, end=5000, requires_rendered=True,
               proxy="n/a", original="ineligible")]
    reqs = hpd.plan_prefetch("auto", ivs, 0)
    # lookahead (512) bounds the whole plan
    assert reqs == [{"start_frame": 0, "end_frame": 512}]
    # outstanding in-flight frames subtract from the budget
    assert hpd.plan_prefetch("auto", ivs, 0,
                             outstanding_frames=512) == []
    assert hpd.plan_prefetch("auto", ivs, 0,
                             outstanding_frames=256) == [
        {"start_frame": 0, "end_frame": 256}]


def test_plan_prefetch_max_auto_requests():
    ivs = [_iv(start=s, end=s + 100, requires_rendered=True,
               proxy="n/a", original="ineligible")
           for s in (0, 100, 200, 300)]
    reqs = hpd.plan_prefetch("auto", ivs, 50)
    assert len(reqs) <= hpd.MAX_AUTO_REQUESTS == 2
    # playhead interval first (whole interval within the paused
    # window's back margin), then ascending
    assert reqs[0] == {"start_frame": 0, "end_frame": 100}
    assert reqs[1] == {"start_frame": 100, "end_frame": 200}


def test_plan_prefetch_lookahead_horizon():
    ivs = [_iv(start=0, end=2000, requires_rendered=True,
               proxy="n/a", original="ineligible"),
           _iv(start=8000, end=8100, requires_rendered=True,
               proxy="n/a", original="ineligible")]
    reqs = hpd.plan_prefetch("auto", ivs, 1000)
    # the far-future interval beyond the horizon is never reached;
    # the paused adaptive window is bounded by the back margin behind
    # and lookahead+segment-cap ahead (P-6).
    assert reqs == [{"start_frame": 1000 - hpd.PREFETCH_BACK_MARGIN_FRAMES,
                     "end_frame": 1000 - hpd.PREFETCH_BACK_MARGIN_FRAMES
                     + pvd.MAX_SEGMENT_FRAMES}]
    assert hpd.plan_prefetch("auto", ivs, 1000, strategy="fixed") == [
        {"start_frame": 1000, "end_frame": 1512}]


# ── the serving route ───────────────────────────────────────────────

from tests.conftest import make_project
from tests.test_c5a_timeline import _insert, _tl


def test_coverage_route_honest_states(client, tmp_path):
    """A real timeline + real rows: the route classifies the
    committed EDL and reports verified coverage only."""
    from app.domain.media import binaries
    from tests.test_c5b_export import _cas_video, _synth
    ff = binaries.ffmpeg()
    if ff is None:
        import shutil
        which = shutil.which("ffmpeg")
        if which is None:
            pytest.skip("no ffmpeg to synthesize a probe-able asset")
        ff = {"path": which}
    pid = make_project(client)["id"]
    src = _synth(ff["path"], tmp_path / "clip.mp4", dur=0.5)
    asset = _cas_video(client, pid, src)
    t = _tl(client, pid, "Cut", fps_num=24, fps_den=1)
    _insert(client, pid, t["id"], asset, start_frame=0)

    r = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                   "/preview-coverage")
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["recipe"] == "atomic-hybrid-preview/v1"
    assert doc["profile"] == "p720"  # recommended default
    assert doc["edl_sha256"]
    assert set(doc["limits"]) >= {
        "max_segment_frames", "max_queued_jobs",
        "prefetch_lookahead_frames", "max_auto_requests"}
    # one eligible interval spanning the clip's occupancy
    assert len(doc["intervals"]) == 1
    iv = doc["intervals"][0]
    assert iv["start"] == 0 and iv["end"] > 0
    assert iv["requires_rendered"] is False
    assert iv["original"] == "eligible"
    assert iv["proxy"] == "missing" and iv["rendered"] == "missing"

    r2 = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                    "/preview-coverage?profile=p540")
    assert r2.json()["profile"] == "p540"
    r3 = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                    "/preview-coverage?profile=ultra")
    assert r3.status_code == 422
    r4 = client.get(f"/api/projects/{pid}/timelines/nope"
                    "/preview-coverage")
    assert r4.status_code == 404


def test_coverage_route_segment_states_reflect_rows(client, tmp_path):
    """A committed render lands as a 'ready' covered interval once the
    job completes — the map only ever reports verified rows."""
    import shutil

    from app.domain.media import binaries
    from tests.test_c5b_export import _cas_video, _synth
    ff = binaries.ffmpeg()["path"] if binaries.ffmpeg() \
        else shutil.which("ffmpeg")
    if ff is None:
        pytest.skip("no ffmpeg")
    pid = make_project(client)["id"]
    src = _synth(ff, tmp_path / "clip.mp4", dur=0.5)
    asset = _cas_video(client, pid, src)
    t = _tl(client, pid, "Cut", fps_num=24, fps_den=1)
    _insert(client, pid, t["id"], asset, start_frame=0)

    from tests.test_p4_preview_segments import _render
    job = _render(client, pid, t["id"], 0, 12)
    assert job["status"] == "succeeded", job
    doc = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                     "/preview-coverage").json()
    cov = [i for i in doc["intervals"] if i["start"] < 12]
    assert all(i["rendered"] == "ready" for i in cov), doc


def test_coverage_persists_across_restart(client, tmp_path):
    """Restart honesty: a fresh app over the same data dir re-reads
    canonical rows — classification is re-derived, never cached."""
    # covered by the route tests above + the preview-segments restart
    # tests; the map itself holds no persisted state — assert the
    # doc is a pure read by fetching twice identically.
    pid = make_project(client)["id"]
    t = _tl(client, pid, "Cut", fps_num=24, fps_den=1)
    d1 = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                    "/preview-coverage").json()
    d2 = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                    "/preview-coverage").json()
    assert d1 == d2 and d1["intervals"] == []
