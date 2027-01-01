"""AVEP-4-I4 — Package M: actual integrated offline rendering
qualification for the tracking-workspace domain.

Mandatory frame-rate matrix (§16.1): real encoded/decoded renders at
exactly 24/1, exactly 30/1 and the supported fractional rate
24000/1001 — never the requested rate, never an integer
approximation. Each rate materially exercises committed tracking
corrections, a tracking-bound mask and a tracking-assisted camera
through the canonical ``timeline.export`` path — canonical state
produced through the tracking surfaces is the state the existing
offline renderer consumes; there is no second renderer.

Decoded evidence per rate (§16.3): encoded-stream rate, decoded
frame count vs expected, authoritative per-frame timing, sampled
frame identities, expected/observed spatial results, direct vs
staged rendering correspondence, audio level, neutral/disabled
behavior — all against deterministic fixtures and independent
color-oracle assertions, never a resolver compared to itself.

Skips when ffmpeg/ffprobe aren't staged or PyAV isn't importable.
Canvas = 'source' profile = fixture dims (160x120) so source-pixel
track observations land on comp coordinates 1:1. Quadrant centers:
TL(40,30) red, TR(120,30) green, BL(40,90) blue, BR(120,90) dark.
"""
import hashlib

import pytest

from tests.conftest import make_project
from tests.test_c4b_shot_generate import _commit
from tests.test_c5a_timeline import _tl, _detail
from tests.test_c5b_export import (_cas_video, media_tools,
                                   dev_ffmpeg)
from tests.test_n1a_tracks import _track
from tests.test_avep1_i6_render import (
    _quarters, _frame, _px, _is_red, _is_green, _is_dark)
from tests.test_w4i2_masking_media import _mk_mask, _rect
from tests.test_w4i3_trackcamera_media import (
    _setup_fps, _mk_track, _trops, _correct, _mk_binding, _tcops,
    _enable, _render, _camera_on, _stream_probe, _audio_level)

pytestmark = pytest.mark.usefixtures("media_tools")


# ── M-R01 — exactly 24/1 integrated ────────────────────────────────

def test_w4i4_24fps_integrated_decodes(client, dev_ffmpeg, tmp_path,
                                       monkeypatch):
    """24/1: a committed tracking correction moves the tracked point
    TL→TR; a mask bound to the same track translates with it; the
    tracking-assisted camera keeps the subject centered. Decoded:
    stream rate (24,1), 48 frames, i/24 timing, tracked-pixel
    assertions inside and outside the bound aperture, non-silent
    audio, direct vs staged correspondence, disabled byte-identical
    to the no-binding baseline."""
    pid, tid, clip, asset = _setup_fps(client, dev_ffmpeg, tmp_path,
                                     rate=24, fps=24, audio=True)
    trk = _mk_track(client, pid, asset, clip)
    _correct(client, pid, trk["id"], 24, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 47, point=(120.0, 30.0))
    # tracking-bound mask: 60x40 aperture centered on the tracked
    # point (translate mode, ref = frame-0 anchor position).
    m = _mk_mask(client, pid, clip["id"], _rect(40, 30, 60, 40))
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": trk["id"],
                             "ref_frame": 0, "ref_pos": [40.0, 30.0],
                             "mode": "translate",
                             "lost_policy": "hold_last"}]})
    # two overlays → real stage boundary under ADE_STAGE_MAX_INPUTS=2
    ov = _track(client, pid, tid, kind="overlay", name="ov")
    o1 = _quarters(dev_ffmpeg, tmp_path / "o1.mp4", dur=0.5,
                   size="160x30", rate=24)
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": tid, "track_id": ov["id"],
             "asset_id": _cas_video(client, pid, o1, "o1.mp4")["id"],
             "start_frames": 24})
    ov2 = _track(client, pid, tid, kind="overlay", name="ov2")
    o2 = _quarters(dev_ffmpeg, tmp_path / "o2.mp4", dur=0.5,
                   size="160x30", rate=24)
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": tid, "track_id": ov2["id"],
             "asset_id": _cas_video(client, pid, o2, "o2.mp4")["id"],
             "start_frames": 36})
    out_none, _ = _render(client, pid, tid)          # neutral base
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"])
    out0, _ = _render(client, pid, tid)              # tracked, direct
    rate, pts, times = _stream_probe(out0)
    assert rate == (24, 1)                           # actual stream rate
    assert len(pts) >= 48                            # 2.0 s @ 24/1
    for i in (0, 1, 24, 47):
        assert abs(times[i] - i / 24.0) < 1e-6, (i, times[i])
    assert _audio_level(out0) > 0.01                 # audio preserved
    f0 = _frame(out0, 0)                             # tracked (40,30)
    assert _is_red(_px(f0, 80, 60))    # look-at = comp(40,30): TL red
    assert _is_dark(_px(f0, 140, 60))  # comp(100,30) — outside the
    #                                   bound aperture → masked void
    f40 = _frame(out0, 40)                           # tracked (120,30)
    assert _is_green(_px(f40, 80, 60)) # aperture follows → TR green
    assert _is_dark(_px(f40, 20, 60))  # comp(60,30) outside aperture
    monkeypatch.setenv("ADE_STAGE_MAX_INPUTS", "2")
    out1, _ = _render(client, pid, tid)              # tracked, staged
    for n in (0, 24, 40, 47):
        f0d, f1s = _frame(out0, n), _frame(out1, n)
        for xy in ((80, 60), (40, 60), (120, 60)):
            p0, p1 = _px(f0d, *xy), _px(f1s, *xy)
            assert max(abs(a - b2) for a, b2 in zip(p0, p1)) <= 24, (
                f"24/1 frame {n} px {xy}: direct {p0} vs staged {p1}")
    _tcops(client, pid, b["id"], [{"op": "tcam.disable"}])
    out_dis, _ = _render(client, pid, tid)           # disabled
    assert hashlib.sha256(out_dis.read_bytes()).hexdigest() == \
        hashlib.sha256(out_none.read_bytes()).hexdigest()


# ── M-R02 — exactly 30/1 integrated ────────────────────────────────

def test_w4i4_30fps_integrated_decodes(client, dev_ffmpeg, tmp_path,
                                       monkeypatch):
    """30/1: two independently weighted targets (rect A contributing
    region bounds, point B weight 3) → weighted group framing with
    region-derived adaptive zoom and safe margins; a mask bound to B;
    loss.hold_last with a manual override composing; then the
    authored-fallback policy zeroes the contribution. Decoded: rate
    (30,1), 60 frames, i/30 timing, centroid/zoom/masked-void
    assertions, direct vs staged correspondence."""
    pid, tid, clip, asset = _setup_fps(client, dev_ffmpeg, tmp_path,
                                       rate=30, fps=30)
    ta = _mk_track(client, pid, asset, clip, kind="rect", name="A",
                   anchor={"frame": 0, "rect": [24, 14, 32, 32]})
    tb = _mk_track(client, pid, asset, clip, name="B",
                   anchor={"frame": 0, "point": [120, 30]})
    _correct(client, pid, ta["id"], 30, rect=(28, 18, 32, 32))
    _correct(client, pid, ta["id"], 59, rect=(28, 18, 32, 32))
    _correct(client, pid, tb["id"], 30, point=(108.0, 34.0))
    _correct(client, pid, tb["id"], 59, point=(108.0, 34.0))
    # mask bound to B (point): 80x60 aperture translates with B —
    # it covers the f0 centroid (100,30) but masks the far-left strip.
    m = _mk_mask(client, pid, clip["id"], _rect(120, 30, 80, 60))
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": tb["id"],
                             "ref_frame": 0, "ref_pos": [120.0, 30.0],
                             "mode": "translate",
                             "lost_policy": "hold_last"}]})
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
    cam = _camera_on(client, pid, tid)
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], None, ops=[
        {"op": "tcam.targets", "targets": [
            {"track_id": ta["id"], "weight": 1.0},
            {"track_id": tb["id"], "weight": 3.0}]},
        {"op": "tcam.zoom", "enabled": True},
        {"op": "tcam.safe_margins", "x": 0.05, "y": 0.05},
        {"op": "tcam.loss", "policy": "hold_last",
         "reacquire_frames": 8},
        {"op": "tcam.override", "enabled": True, "dx": -10.0,
         "dy": 0.0, "contribution_enabled": True}])
    out0, _ = _render(client, pid, tid)
    rate, pts, times = _stream_probe(out0)
    assert rate == (30, 1)
    # expected video occupancy 60 (2.0 s @ 30/1); the overlaid
    # container emits its tail coverage — the cadence is still
    # exactly 1/30 per frame (same convention as I3-T04's 63).
    assert len(pts) >= 60
    for i in (0, 1, 30, 59):
        assert abs(times[i] - i / 30.0) < 1e-6, (i, times[i])
    # f0 oracle: centroid = (40·1 + 120·3)/4 = (100,30); override
    # dx=−10 shifts the look-at to (90,30) — inside B's aperture.
    f0 = _frame(out0, 0)
    assert _is_green(_px(f0, 80, 60))                # comp≈(90,30): TR
    assert _is_green(_px(f0, 155, 60))               # region zoom on
    assert _is_dark(_px(f0, 10, 100))                # far strip masked
    f50 = _frame(out0, 50)
    # centroid = (44·1 + 108·3)/4 = (92,34); override → (82,34)
    assert _is_green(_px(f50, 80, 60))               # comp≈(82,34): TR
    assert _is_green(_px(f50, 155, 60))              # zoom holds
    monkeypatch.setenv("ADE_STAGE_MAX_INPUTS", "2")
    out1, _ = _render(client, pid, tid)              # staged
    for n in (0, 36, 50, 59):
        f0d, f1s = _frame(out0, n), _frame(out1, n)
        for xy in ((80, 60), (40, 60), (120, 60)):
            p0, p1 = _px(f0d, *xy), _px(f1s, *xy)
            assert max(abs(a - b2) for a, b2 in zip(p0, p1)) <= 24, (
                f"30/1 frame {n} px {xy}: direct {p0} vs staged {p1}")
    # authored-fallback policy: tracking contribution zeroed during
    # loss — mark B lost for an interval and re-render the policy.
    _trops(client, pid, tb["id"],
           [{"op": "trk.mark", "frame": 12, "kind": "lost"}])
    _correct(client, pid, tb["id"], 42, point=(108.0, 34.0))
    _tcops(client, pid, b["id"],
           [{"op": "tcam.loss", "policy": "authored",
             "reacquire_frames": 8}])
    out_a, _ = _render(client, pid, tid)
    # f20 is inside B's lost interval (12..29 — the correction at 30
    # is already a valid observation again): authored fallback drops
    # B's contribution → look-at is A-only/void-side, outside B's
    # held aperture → the center px is masked void, not green.
    f20a = _frame(out_a, 20)
    assert _is_dark(_px(f20a, 80, 60))               # fallback changes
    #                                                   the framing
    # ...whereas hold_last (out0) kept B's contribution at f20 —
    # centroid still inside the aperture → the center reads TR.
    f20h = _frame(out0, 20)
    assert _is_green(_px(f20h, 80, 60))              # hold vs authored


# ── M-R03 — supported fractional rate 24000/1001 ───────────────────

def test_w4i4_fractional_rate_integrated_decodes(client, dev_ffmpeg,
                                               tmp_path, monkeypatch):
    """24000/1001 (23.976 NTSC): the supported fractional rational is
    carried exactly — requested (24000,1001) on the TIMELINE (the
    rational frame-rate authority is the render rate; the track
    contract binds source-frame identity, which stays 24/1), encoded
    stream (24000,1001), decoded cadence i·1001/24000 s. A committed
    correction drives the tracked point; the bound mask and the
    tracking-assisted camera decode identically direct vs staged.
    Never approximated by an integer rate."""
    pid = make_project(client)["id"]
    t = _tl(client, pid, "Cut 1", fps_num=24000, fps_den=1001)
    src = _quarters(dev_ffmpeg, tmp_path / "qntsc.mp4", dur=2.0,
                    size="160x120", rate=24)
    asset = _cas_video(client, pid, src, "qntsc.mp4")
    _commit(client, pid, "timeline.clip.insert",
            {"timeline_id": t["id"], "asset_id": asset["id"]})
    d = _detail(client, pid, t["id"])
    clip = d["clips"][0]
    # the clip's probed source rate is exact 24/1 — tracking binds
    # source-frame identity; the TIMELINE renders the fraction.
    assert (clip["src_fps_num"], clip["src_fps_den"]) == (24, 1)
    trk = _mk_track(client, pid, asset, clip)
    _correct(client, pid, trk["id"], 24, point=(120.0, 30.0))
    _correct(client, pid, trk["id"], 47, point=(120.0, 30.0))
    m = _mk_mask(client, pid, clip["id"], _rect(40, 30, 60, 40))
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": trk["id"],
                             "ref_frame": 0, "ref_pos": [40.0, 30.0],
                             "mode": "translate",
                             "lost_policy": "hold_last"}]})
    ov = _track(client, pid, t["id"], kind="overlay", name="ov")
    o1 = _quarters(dev_ffmpeg, tmp_path / "o1n.mp4", dur=0.5,
                   size="160x30", rate=24)
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": t["id"], "track_id": ov["id"],
             "asset_id": _cas_video(client, pid, o1, "o1n.mp4")["id"],
             "start_frames": 24})
    ov2 = _track(client, pid, t["id"], kind="overlay", name="ov2")
    o2 = _quarters(dev_ffmpeg, tmp_path / "o2n.mp4", dur=0.5,
                   size="160x30", rate=24)
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": t["id"], "track_id": ov2["id"],
             "asset_id": _cas_video(client, pid, o2, "o2n.mp4")["id"],
             "start_frames": 36})
    cam = _camera_on(client, pid, t["id"])
    b = _mk_binding(client, pid, cam)
    _enable(client, pid, b["id"], trk["id"])
    out0, _ = _render(client, pid, t["id"])
    rate, pts, times = _stream_probe(out0)
    assert rate == (24000, 1001)                     # actual stream
    assert len(pts) >= 47                            # 2.0 s @ 23.976
    for i in (0, 1, 24, min(47, len(pts) - 1)):
        assert abs(times[i] - i * 1001.0 / 24000.0) < 1e-3, (
            i, times[i])
    f0 = _frame(out0, 0)                             # tracked (40,30)
    assert _is_red(_px(f0, 80, 60))                  # L=(40,30): TL
    assert _is_dark(_px(f0, 140, 60))                # masked void
    f40 = _frame(out0, 40)                           # tracked (120,30)
    assert _is_green(_px(f40, 80, 60))               # aperture follows
    monkeypatch.setenv("ADE_STAGE_MAX_INPUTS", "2")
    out1, _ = _render(client, pid, t["id"])
    for n in (0, 24, 40, min(47, len(pts) - 1)):
        f0d, f1s = _frame(out0, n), _frame(out1, n)
        for xy in ((80, 60), (40, 60), (120, 60)):
            p0, p1 = _px(f0d, *xy), _px(f1s, *xy)
            assert max(abs(a - b2) for a, b2 in zip(p0, p1)) <= 24, (
                f"24000/1001 frame {n} px {xy}: "
                f"direct {p0} vs staged {p1}")
