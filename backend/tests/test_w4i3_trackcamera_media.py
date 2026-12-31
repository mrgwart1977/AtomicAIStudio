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
