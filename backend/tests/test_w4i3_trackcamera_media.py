"""AVEP-4-I3 — decoded-media qualification for tracking cameras.

Real ffmpeg renders through the governed ``timeline.export`` path —
decoded output frames (PyAV) verify the canonical tracking-camera
semantics end to end: tracked-subject pursuit moves the rendered view,
the lost-target policies (hold-last / authored-fallback / refuse)
behave exactly as declared, a disabled binding is byte-identical to
no binding, timeline scoping and the declared window are honored,
manual camera overrides compose, and the staged submix path decodes
identically.

Skips when ffmpeg/ffprobe aren't staged or PyAV isn't importable.
The canvas is the 'source' profile = the fixture's own 160x120 dims,
so track observations (source-pixel domain) land on comp coordinates
1:1. Quadrant centers: TL(40,30) red, TR(120,30) green, BL(40,90)
blue, BR(120,90) dark. Camera cx/cy are offsets from comp center —
authored neutral leaves the view centered; a tracking contribution
shifts the look-at so output CENTER samples the tracked comp point.
"""
import hashlib
from pathlib import Path

import pytest

from tests.conftest import make_project, wait_for_job
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _tl, _detail
from tests.test_c5b_export import (_cas_video, media_tools,
                                   dev_ffmpeg)
from tests.test_n1a_tracks import _track
from tests.test_avep1_i6_render import (
    _quarters, _frame, _px, _is_red, _is_green, _is_blue, _is_dark)
from tests.test_avep3_i3_camera import (
    _assign, _cam_id, _mkcam, _spec, _static)
from tests.test_w4i2_masking_media import _mk_mask, _rect

pytestmark = pytest.mark.usefixtures("media_tools")


# ── fixtures + helpers ─────────────────────────────────────────────

def _setup(client, dev_ffmpeg, tmp_path, *, dur=2.0, size="160x120",
           rate=24):
    """One clip on the base lane, real bytes in CAS."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    src = _quarters(dev_ffmpeg, tmp_path / "q.mp4", dur=dur,
                    size=size, rate=rate)
    asset = _cas_video(client, pid, src, "q.mp4")
    _commit(client, pid, "timeline.clip.insert",
            {"timeline_id": t["id"], "asset_id": asset["id"]})
    d = _detail(client, pid, t["id"])
    return pid, t["id"], d["clips"][0], asset


def _camera_on(client, pid, tid, name="TC", **spec):
    """Enabled camera, timeline-fallback assigned."""
    _mkcam(client, pid, name,
           spec=_spec(**{k: _static(v) for k, v in spec.items()})
           if spec else _spec(),
           enabled=True)
    cam = _cam_id(client, pid, name)
    _assign(client, pid, tid, cam)
    return cam


def _mk_track(client, pid, asset, clip, kind="point", anchor=None,
              name=None):
    payload = {"kind": kind, "source_asset_id": asset["id"],
                   "clip_id": clip["id"],
                   "anchor": anchor or {"frame": 0, "point": [40, 30]}}
    if name is not None:
        payload["name"] = name
    _commit(client, pid, "track.create", payload)
    rows = client.get(f"/api/projects/{pid}/tracks").json()
    if name is not None:
        return next(t for t in rows if t["name"] == name)
    return rows[-1]


def _trops(client, pid, track_id, ops):
    return _commit(client, pid, "track.ops",
                   {"track_id": track_id, "operations": ops})


def _correct(client, pid, track_id, frame, point=None, rect=None):
    geo = {"point": list(point)} if point is not None \
        else {"rect": list(rect)}
    return _trops(client, pid, track_id,
                  [{"op": "trk.correct", "frame": frame,
                    "geometry": geo}])


def _mk_binding(client, pid, cam, timeline_id=None):
    payload = {"camera_id": cam}
    if timeline_id is not None:
        payload["timeline_id"] = timeline_id
    _commit(client, pid, "trackcamera.create", payload)
    rows = client.get(f"/api/projects/{pid}/tracking-cameras").json()
    return rows[-1]


def _tcops(client, pid, binding_id, ops, expect=200):
    return _commit(client, pid, "trackcamera.ops",
                   {"binding_id": binding_id, "operations": ops},
                   expect=expect)


def _enable(client, pid, binding_id, track_id=None, ops=()):
    seq = []
    if track_id is not None:
        seq.append({"op": "tcam.targets",
                    "targets": [{"track_id": track_id}]})
    seq += [{"op": "tcam.smooth", "tau_seconds": 0.01},
            {"op": "tcam.deadzone", "w": 0.0, "h": 0.0},
            *ops,
            {"op": "tcam.enable"}]
    return _tcops(client, pid, binding_id, seq)


def _render(client, pid, tid, profile="source", expect="succeeded"):
    p = _preview(client, pid, "timeline.export",
                 {"timeline_id": tid, "profile": profile})
    rt = p["resolved_timeline"]
    r = _commit(client, pid, "timeline.export",
                {"timeline_id": tid, "profile": profile,
                 "expected_timeline": {"id": tid,
                                       "revision": rt["revision"]},
                 "expected_edl_sha": rt["edl_sha256"]})
    job = wait_for_job(client, pid, r["job_id"], timeout=180)
    assert job["status"] == expect, job.get("error") or job
    if expect != "succeeded":
        return None, r
    items = client.get(f"/api/projects/{pid}/assets").json()["items"]
    out = next(a for a in items if a["origin"] == "rendered")
    return (Path(client.app.state.settings.data_dir) / out["uri"], r)


# ── Package M — tracked pursuit decodes ────────────────────────────

def test_trackcamera_follows_subject_decodes(client, dev_ffmpeg,
                                             tmp_path):
    """The rendered view follows the tracked point: TL red at frame 0,
    TR green once the subject has crossed — output center samples the
    tracked comp position; the vacated corner reads explicit void."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    _correct(client, pid, trk["id"], 12, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 47, point=(120.0, 30.0))
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"])
    out, _ = _render(client, pid, tid)
    f0 = _frame(out, 0)
    assert _is_red(_px(f0, 80, 60))     # look-at = tracked (40,30)
    assert _is_dark(_px(f0, 2, 2))      # off-comp corner = void
    f40 = _frame(out, 40)
    assert _is_green(_px(f40, 80, 60))  # followed to (120,30)


def test_multi_target_weighted_centroid_decodes(client, dev_ffmpeg,
                                                tmp_path):
    """Two tracked subjects compose a weighted look-at: A at (40,30)
    weight 1 vs B at (120,30) weight 3 → centroid (100,30) inside the
    green quadrant — group framing decodes, not single-target reuse."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    ta = _mk_track(client, pid, asset, clip, name="A",
                   anchor={"frame": 0, "point": [40, 30]})
    tb = _mk_track(client, pid, asset, clip, name="B",
                   anchor={"frame": 0, "point": [120, 30]})
    for t in (ta, tb):
        _correct(client, pid, t["id"], 47,
                 point=(40.0, 30.0) if t is ta else (120.0, 30.0))
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], None, ops=[
        {"op": "tcam.targets", "targets": [
            {"track_id": ta["id"], "weight": 1.0},
            {"track_id": tb["id"], "weight": 3.0}]}])
    out, _ = _render(client, pid, tid)
    f0 = _frame(out, 0)
    # centroid (100,30) → look-at → center px reads comp (100,30): TR
    assert _is_green(_px(f0, 80, 60))


def test_hold_last_decodes(client, dev_ffmpeg, tmp_path):
    """loss.hold_last keeps the last qualified contribution inside a
    lost interval — the rendered view stays on TL red until the
    subject is observed again, then resumes following to TR."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    _trops(client, pid, trk["id"],
           [{"op": "trk.mark", "frame": 12, "kind": "lost"}])
    _correct(client, pid, trk["id"], 24, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 47, point=(120.0, 30.0))
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"],
            ops=({"op": "tcam.loss", "policy": "hold_last"},))
    out, _ = _render(client, pid, tid)
    f14 = _frame(out, 14)
    assert _is_red(_px(f14, 80, 60))    # held at (40,30) through loss
    f40 = _frame(out, 40)
    assert _is_green(_px(f40, 80, 60))  # resumed at (120,30)


def test_authored_fallback_decodes(client, dev_ffmpeg, tmp_path):
    """loss.authored zeroes the tracking contribution during loss —
    the authored camera (offset +60,+20 → L=(140,80) BR dark) renders
    instead; while observed the contribution composes with it
    (tracked (40,30) → L=(100,50) TR green) — the two states decode
    as different colors."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    _trops(client, pid, trk["id"],
           [{"op": "trk.mark", "frame": 12, "kind": "lost"}])
    _correct(client, pid, trk["id"], 24, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 47, point=(120.0, 30.0))
    cam = _camera_on(client, pid, tid, cx=60.0, cy=20.0)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"],
            ops=({"op": "tcam.loss", "policy": "authored"},))
    out, _ = _render(client, pid, tid)
    f14 = _frame(out, 14)
    assert _is_dark(_px(f14, 80, 60))   # authored-only L=(140,80)
    f0 = _frame(out, 0)
    assert _is_green(_px(f0, 80, 60))   # tracked → L=(100,50)


def test_refuse_fails_job(client, dev_ffmpeg, tmp_path):
    """loss.refuse is a committed-unrenderable state inside a lost
    interval — the export job fails closed, no output asset."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    _trops(client, pid, trk["id"],
           [{"op": "trk.mark", "frame": 12, "kind": "lost"}])
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"],
            ops=({"op": "tcam.loss", "policy": "refuse"},))
    _render(client, pid, tid, expect="failed")


def test_disabled_binding_byte_identical(client, dev_ffmpeg,
                                         tmp_path):
    """A committed DISABLED binding renders identically to no binding
    — the legacy path is preserved byte-for-byte."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    cam = _camera_on(client, pid, tid)
    out0, _ = _render(client, pid, tid)
    _mk_binding(client, pid, cam)
    _tcops(client, pid,
           client.get(f"/api/projects/{pid}/tracking-cameras"
                      ).json()[-1]["id"],
           [{"op": "tcam.targets", "targets": [
               {"track_id": trk["id"]}]}])
    out1, _ = _render(client, pid, tid)
    assert hashlib.sha256(out0.read_bytes()).hexdigest() == \
        hashlib.sha256(out1.read_bytes()).hexdigest()


def test_other_timeline_scope_inert(client, dev_ffmpeg, tmp_path):
    """A binding scoped to a DIFFERENT timeline is declared inert on
    this timeline — authored camera renders throughout."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    t2 = _tl(client, pid, name="Other")
    trk = _mk_track(client, pid, asset, clip)
    _correct(client, pid, trk["id"], 12, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 47, point=(120.0, 30.0))
    cam = _camera_on(client, pid, tid, cx=40.0, cy=30.0)
    b = _mk_binding(client, pid, cam, timeline_id=t2["id"])
    _enable(client, pid, b["id"], trk["id"])
    out, _ = _render(client, pid, tid)
    f0 = _frame(out, 0)
    assert _is_dark(_px(f0, 80, 60))    # authored L=(120,90): BR dark
    f40 = _frame(out, 40)
    assert _is_dark(_px(f40, 80, 60))   # inert even where the track
    #                                     resolves on this timeline


def test_declared_window_out_of_scope_decodes(client, dev_ffmpeg,
                                              tmp_path):
    """window.from_frame bounds the tracking contribution — frames
    before it render authored (offset +20,+20 → L=(100,80) BR dark),
    frames inside follow (tracked (120,30) → L=(140,50) TR)."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    _correct(client, pid, trk["id"], 12, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 47, point=(120.0, 30.0))
    cam = _camera_on(client, pid, tid, cx=20.0, cy=20.0)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"],
            ops=({"op": "tcam.window", "from_frame": 24},))
    out, _ = _render(client, pid, tid)
    f10 = _frame(out, 10)
    assert _is_dark(_px(f10, 80, 60))   # out-of-scope → authored
    f40 = _frame(out, 40)
    assert _is_green(_px(f40, 80, 60))  # in-window → tracked


def test_manual_override_decodes(client, dev_ffmpeg, tmp_path):
    """tcam.override dx/dy composes on the tracked contribution — a
    +80 px correction lands the look-at on TR green at frame 0."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    _correct(client, pid, trk["id"], 47, point=(40.0, 30.0))
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"],
            ops=({"op": "tcam.override", "enabled": True, "dx": 80.0,
                  "dy": 0.0, "contribution_enabled": True},))
    out, _ = _render(client, pid, tid)
    f0 = _frame(out, 0)
    # tracked (40,30) → contribution -40; authored 0 + override +80
    # → look-at (120,30)
    assert _is_green(_px(f0, 80, 60))


def test_rect_region_adaptive_zoom_decodes(client, dev_ffmpeg,
                                           tmp_path):
    """A rect target contributes a REGION — adaptive zoom tightens the
    view around the tracked box (center stays on the subject; the
    zoomed frame reads subject color over a larger area)."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip, kind="rect",
                    anchor={"frame": 0, "rect": [24, 14, 32, 32]})
    _correct(client, pid, trk["id"], 47, rect=(24, 14, 32, 32))
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"],
            ops=({"op": "tcam.zoom", "enabled": True},))
    out, _ = _render(client, pid, tid)
    f0 = _frame(out, 0)
    assert _is_red(_px(f0, 80, 60))     # rect center (40,30) anchored
    assert _is_red(_px(f0, 100, 60))    # zoomed-in: still inside red


def test_staged_path_trackcamera_decodes(client, dev_ffmpeg, tmp_path,
                                         monkeypatch):
    """ADE_STAGE_MAX_INPUTS=2 with overlay lanes forces real ffv1
    stage boundaries; the tracking camera decodes identically through
    the staged path (absolute-frame camera tables)."""
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    _correct(client, pid, trk["id"], 12, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 47, point=(120.0, 30.0))
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"])
    # two non-overlapping overlays → ever-active inputs exceed 2 →
    # a real stage boundary inside the tracked program
    ov = _track(client, pid, tid, kind="overlay", name="ov")
    o1 = _quarters(dev_ffmpeg, tmp_path / "o1.mp4", dur=0.5,
                   size="160x30")
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": tid, "track_id": ov["id"],
             "asset_id": _cas_video(client, pid, o1, "o1.mp4")["id"],
             "start_frames": 24})
    ov2 = _track(client, pid, tid, kind="overlay", name="ov2")
    o2 = _quarters(dev_ffmpeg, tmp_path / "o2.mp4", dur=0.5,
                   size="160x30")
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": tid, "track_id": ov2["id"],
             "asset_id": _cas_video(client, pid, o2, "o2.mp4")["id"],
             "start_frames": 36})
    out0, _ = _render(client, pid, tid)
    monkeypatch.setenv("ADE_STAGE_MAX_INPUTS", "2")
    out1, _ = _render(client, pid, tid)
    for n in (0, 14, 40, 47):
        f0, f1 = _frame(out0, n), _frame(out1, n)
        for xy in ((80, 60), (40, 60), (120, 60)):
            p0, p1 = _px(f0, *xy), _px(f1, *xy)
            assert max(abs(a - b) for a, b in zip(p0, p1)) <= 24, (
                f"frame {n} px {xy}: direct {p0} vs staged {p1}")


# ── Q1 — actual 30/1 FPS qualification (T01–T04) ──────────────────
#
# The 24 FPS suite above established every behavioral item; Q1 pins
# the missing rate dimension: a committed tracking-camera binding
# driving a REAL 30/1 export, measured on the decoded stream — never
# the requested rate. Oracle is the same independent composition
# convention: look-at L = comp center + (D − center)·strength +
# authored + override where D is the anchor-shifted, offset-adjusted
# tracked anchor; a comp point P appears on screen at C + (P − L)·z.


def _setup_fps(client, dev_ffmpeg, tmp_path, *, dur=2.0, size="160x120",
               rate=30, fps=30, audio=False):
    """Rate-pinned variant of _setup: source rate AND timeline fps."""
    pid = make_project(client)["id"]
    t = _tl(client, pid, fps_num=fps)
    src = _quarters(dev_ffmpeg, tmp_path / "q30.mp4", dur=dur,
                    size=size, rate=rate, audio=audio)
    asset = _cas_video(client, pid, src, "q30.mp4")
    _commit(client, pid, "timeline.clip.insert",
            {"timeline_id": t["id"], "asset_id": asset["id"]})
    d = _detail(client, pid, t["id"])
    return pid, t["id"], d["clips"][0], asset


def _stream_probe(path):
    """Encoded-stream identity + authoritative decoded timing (PyAV
    on the rendered artifact): container rate, frame count, pts and
    per-frame seconds — never the requested rate."""
    av = pytest.importorskip("av")
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        rate = (v.average_rate.numerator, v.average_rate.denominator)
        pts, times = [], []
        for f in c.decode(video=0):
            pts.append(f.pts)
            times.append(float(f.time))
    return rate, pts, times


def _audio_level(path):
    """Mean |sample| of the decoded audio — a committed 440 Hz sine
    reads materially non-silent; silence reads ~0. Pure-stdlib PCM
    decode (fltp/s16p), no numpy dependency."""
    av = pytest.importorskip("av")
    import array
    with av.open(str(path)) as c:
        for f in c.decode(audio=0):
            raw = bytes(f.planes[0])
            fmt = getattr(f.format, "name", "") or ""
            arr = array.array("f" if "flt" in fmt else "h", raw)
            if len(arr):
                return float(sum(abs(x) for x in arr) / len(arr))
    return 0.0


def test_trackcamera_30fps_single_subject_decodes(client, dev_ffmpeg,
                                                  tmp_path):
    """T01 — 30/1: moving tracked subject on a deterministic
    trajectory, smoothing + framing offset composing, independent
    look-at oracle, decoded subject position and stream timing."""
    pid, tid, clip, asset = _setup_fps(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    _correct(client, pid, trk["id"], 36, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 59, point=(120.0, 30.0))
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"],
            ops=({"op": "tcam.offset", "x": 20.0, "y": -20.0},))
    out, _ = _render(client, pid, tid)
    rate, pts, times = _stream_probe(out)
    assert rate == (30, 1)
    assert len(pts) == 60                        # 2.0 s @ 30/1
    # authoritative timing: frame i presents at i/30 s
    for i in (0, 1, 15, 30, 59):
        assert abs(times[i] - i / 30.0) < 1e-6, (i, times[i])
    # independent oracle: D = T + (20,−20); L = C + (D − C)·1
    f0 = _frame(out, 0)                          # T=(40,30) → L=(60,10)
    assert _is_red(_px(f0, 80, 60))              # comp(60,10): TL
    assert _is_red(_px(f0, 60, 80))              # subject S=(60,80) red
    f50 = _frame(out, 50)                        # T=(120,30) → L=(140,10)
    assert _is_green(_px(f50, 80, 60))           # comp(140,10): TR
    assert _is_green(_px(f50, 60, 80))           # subject stays S=(60,80)


def test_trackcamera_30fps_group_zoom_decodes(client, dev_ffmpeg,
                                              tmp_path):
    """T02 — 30/1: two independently moving targets (rect A weight 1
    contributing region bounds, point B weight 3 contributing no
    region — honest point-only), weighted group framing and
    region-derived adaptive zoom with safe margins."""
    pid, tid, clip, asset = _setup_fps(client, dev_ffmpeg, tmp_path)
    ta = _mk_track(client, pid, asset, clip, kind="rect", name="A",
                   anchor={"frame": 0, "rect": [24, 14, 32, 32]})
    tb = _mk_track(client, pid, asset, clip, name="B",
                   anchor={"frame": 0, "point": [120, 30]})
    _correct(client, pid, ta["id"], 30, rect=(28, 18, 32, 32))
    _correct(client, pid, ta["id"], 59, rect=(28, 18, 32, 32))
    _correct(client, pid, tb["id"], 30, point=(108.0, 34.0))
    _correct(client, pid, tb["id"], 59, point=(108.0, 34.0))
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], None, ops=[
        {"op": "tcam.targets", "targets": [
            {"track_id": ta["id"], "weight": 1.0},
            {"track_id": tb["id"], "weight": 3.0}]},
        {"op": "tcam.zoom", "enabled": True},
        {"op": "tcam.safe_margins", "x": 0.05, "y": 0.05}])
    out, _ = _render(client, pid, tid)
    rate, pts, _ = _stream_probe(out)
    assert rate == (30, 1) and len(pts) == 60
    f0 = _frame(out, 0)
    # weighted centroid (40·1 + 120·3)/4 = (100,30) → L=(100,30)
    assert _is_green(_px(f0, 80, 60))            # comp(100,30): TR
    # A's region ~32 px → zoom ≳ 1.5: px(155,60) still samples
    # comp(≈140,30) TR green — at z=1 it would read comp(175,30) void.
    assert _is_green(_px(f0, 155, 60))           # zoom engaged
    f50 = _frame(out, 50)
    # centroid (44·1 + 108·3)/4 = (92,34) → L=(92,34)
    assert _is_green(_px(f50, 80, 60))           # comp(92,34): TR
    assert _is_green(_px(f50, 155, 60))          # zoom holds at f50


def test_trackcamera_30fps_loss_override_decodes(client, dev_ffmpeg,
                                                 tmp_path):
    """T03 — 30/1 temporal transitions: valid → lost → reacquire with
    hold_last + manual override composing (render 1) and authored
    fallback zeroing the contribution (render 2); corrected
    observations are the tracking authority throughout."""
    pid, tid, clip, asset = _setup_fps(client, dev_ffmpeg, tmp_path)
    trk = _mk_track(client, pid, asset, clip)
    # f17 is the last VALID boundary: the mark at 18 blocks bridging
    # to the next anchor at 42 → frames 18..41 are the lost interval.
    _correct(client, pid, trk["id"], 17, point=(40.0, 30.0))
    _trops(client, pid, trk["id"],
           [{"op": "trk.mark", "frame": 18, "kind": "lost"}])
    _correct(client, pid, trk["id"], 42, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 59, point=(120.0, 30.0))
    cam = _camera_on(client, pid, tid, cx=60.0, cy=20.0)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"], ops=[
        {"op": "tcam.loss", "policy": "hold_last",
         "reacquire_frames": 8},
        {"op": "tcam.override", "enabled": True, "dx": -50.0,
         "dy": 0.0, "contribution_enabled": True}])
    out_h, _ = _render(client, pid, tid)
    rate, pts, _ = _stream_probe(out_h)
    assert rate == (30, 1) and len(pts) == 60
    # ox = T − C; cx = ox + authored(60) + override(−50); cy similarly
    f17 = _frame(out_h, 17)    # valid T=(40,30): cx=−30 → L=(50,50)
    assert _is_red(_px(f17, 80, 60))             # comp(50,50): TL
    f30 = _frame(out_h, 30)    # lost → held contribution: same L
    assert _is_red(_px(f30, 80, 60))             # still comp(50,50)
    assert _is_red(_px(f30, 50, 40))             # subject held at
    #                                            screen (50,40)
    f55 = _frame(out_h, 55)    # reacquired T=(120,30): cx=+50 →
    #                          L=(130,50)
    assert _is_green(_px(f55, 80, 60))           # comp(130,50): TR
    assert _is_green(_px(f55, 50, 40))           # subject now green at
    #                                            the same anchor
    _tcops(client, pid, b["id"],
           [{"op": "tcam.loss", "policy": "authored",
             "reacquire_frames": 8}])
    out_a, _ = _render(client, pid, tid)
    f17a = _frame(out_a, 17)                     # valid → same as hold
    assert _is_red(_px(f17a, 80, 60))
    f30a = _frame(out_a, 30)                     # lost → authored +
    # override: cx=+10,cy=+20 → L=(90,80)
    assert _is_dark(_px(f30a, 80, 60))           # comp(90,80): BR dark
    f55a = _frame(out_a, 55)                     # reacquired → L=(130,50)
    assert _is_green(_px(f55a, 80, 60))


def test_trackcamera_30fps_staged_audio_mask_decodes(
        client, dev_ffmpeg, tmp_path, monkeypatch):
    """T04 — 30/1 integrated continuity: non-silent audio, committed
    mask aperture, overlay stage boundary — direct vs staged decode
    identically; a disabled binding is byte-identical to none."""
    pid, tid, clip, asset = _setup_fps(client, dev_ffmpeg, tmp_path,
                                       audio=True)
    trk = _mk_track(client, pid, asset, clip)
    _correct(client, pid, trk["id"], 18, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 59, point=(120.0, 30.0))
    _mk_mask(client, pid, clip["id"],
             _rect(80.0, 30.0, 160.0, 60.0))     # top-half aperture
    ov = _track(client, pid, tid, kind="overlay", name="ov")
    o1 = _quarters(dev_ffmpeg, tmp_path / "o1.mp4", dur=0.5,
                   size="160x30", rate=30)
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": tid, "track_id": ov["id"],
             "asset_id": _cas_video(client, pid, o1, "o1.mp4")["id"],
             "start_frames": 36})
    ov2 = _track(client, pid, tid, kind="overlay", name="ov2")
    o2 = _quarters(dev_ffmpeg, tmp_path / "o2.mp4", dur=0.5,
                   size="160x30", rate=30)
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": tid, "track_id": ov2["id"],
             "asset_id": _cas_video(client, pid, o2, "o2.mp4")["id"],
             "start_frames": 48})
    out_none, _ = _render(client, pid, tid)      # neutral baseline
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"])
    out0, _ = _render(client, pid, tid)          # tracked, direct
    rate, pts, times = _stream_probe(out0)
    assert rate == (30, 1)
    # expected video occupancy 60 (2.0 s @ 30/1); the audio-bearing
    # container emits its audio-tail coverage — observed 63; the
    # cadence is still exactly 1/30 per frame.
    assert len(pts) >= 60
    for i in (0, 30, 59):
        assert abs(times[i] - i / 30.0) < 1e-6
    assert _audio_level(out0) > 0.01             # non-silent AAC
    f0 = _frame(out0, 0)                         # tracked (40,30)
    assert _is_red(_px(f0, 80, 60))              # L=(40,30): TL
    f50 = _frame(out0, 50)                       # tracked (120,30)
    assert _is_green(_px(f50, 80, 60))           # L=(120,30): TR
    assert _is_dark(_px(f50, 80, 100))           # comp(120,70): masked
    f10 = _frame(out0, 10)                       # follow in progress
    assert _is_green(_px(f10, 80, 60)) or _is_red(_px(f10, 80, 60))
    monkeypatch.setenv("ADE_STAGE_MAX_INPUTS", "2")
    out1, _ = _render(client, pid, tid)          # tracked, staged
    for n in (0, 36, 50, 59):
        f0, f1 = _frame(out0, n), _frame(out1, n)
        for xy in ((80, 60), (40, 60), (120, 60)):
            p0, p1 = _px(f0, *xy), _px(f1, *xy)
            assert max(abs(a - b) for a, b in zip(p0, p1)) <= 24, (
                f"frame {n} px {xy}: direct {p0} vs staged {p1}")
    _tcops(client, pid, b["id"], [{"op": "tcam.disable"}])
    out_dis, _ = _render(client, pid, tid)
    assert hashlib.sha256(out_dis.read_bytes()).hexdigest() == \
        hashlib.sha256(out_none.read_bytes()).hexdigest()
