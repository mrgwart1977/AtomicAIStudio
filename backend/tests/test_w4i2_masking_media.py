"""AVEP-4-I2 — decoded-media qualification for canonical masking.

Real ffmpeg renders through the governed ``timeline.export`` path —
decoded output frames (PyAV) verify the canonical mask semantics per
Package K: all four shape kinds, feather, expansion/contraction,
opacity, inversion, the ordered add/subtract/intersect stack,
animated mask geometry, tracking-linked movement, manual corrections,
the lost-target policies, existing source alpha, direct AND staged
render paths, multi-lane reveal, and mask-free neutrality.

Skips when ffmpeg/ffprobe aren't staged or PyAV isn't importable.
The canvas is the 'source' profile = the fixture's own 160x120 dims,
so mask geometry (source-pixel domain) lands on canvas coordinates
1:1. Quadrant centers: TL(40,30) TR(120,30) BL(40,90) BR(120,90).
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

pytestmark = pytest.mark.usefixtures("media_tools")


# ── fixtures + helpers ─────────────────────────────────────────────

def _rect(cx=40.0, cy=30.0, w=80.0, h=60.0):
    return {"kind": "rect", "rect": {"cx": cx, "cy": cy, "w": w,
                                     "h": h, "rotation_deg": 0.0}}


def _ellipse(cx=40.0, cy=30.0, rx=30.0, ry=20.0):
    return {"kind": "ellipse",
            "ellipse": {"cx": cx, "cy": cy, "rx": rx, "ry": ry,
                        "rotation_deg": 0.0}}


def _poly(pts):
    return {"kind": "polygon",
            "polygon": {"vertices": [{"id": f"v{i}", "x": float(x),
                                      "y": float(y)}
                                     for i, (x, y) in
                                     enumerate(pts)],
                        "fill_rule": "nonzero"}}


def _bez_circle(cx, cy, r):
    k = 0.5523 * r

    def a(i, x, y, hin, hout):
        return {"id": i, "x": x, "y": y, "in": hin, "out": hout}
    return {"kind": "bezier",
            "bezier": {"anchors": [
                a("a", cx + r, cy, [cx + r, cy - k], [cx + r, cy + k]),
                a("b", cx, cy + r, [cx + k, cy + r], [cx - k, cy + r]),
                a("c", cx - r, cy, [cx - r, cy + k], [cx - r, cy - k]),
                a("d", cx, cy - r, [cx - k, cy - r], [cx + k, cy - k]),
            ]}}


def _setup(client, dev_ffmpeg, tmp_path, *, dur=2.0, size="160x120",
           rate=24, audio=False):
    """One clip on the base lane, real bytes in CAS."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    src = _quarters(dev_ffmpeg, tmp_path / "q.mp4", dur=dur,
                    size=size, rate=rate, audio=audio)
    asset = _cas_video(client, pid, src, "q.mp4")
    _commit(client, pid, "timeline.clip.insert",
            {"timeline_id": t["id"], "asset_id": asset["id"]})
    d = _detail(client, pid, t["id"])
    return pid, t["id"], d["clips"][0], asset


def _mk_mask(client, pid, clip_id, shape=None, **kw):
    payload = {"clip_id": clip_id,
               "shape": shape or _rect(), **kw}
    _commit(client, pid, "mask.create", payload)
    stack = client.get(
        f"/api/projects/{pid}/clips/{clip_id}/masks").json()
    return stack["masks"][-1]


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


def _alpha_mov(ffmpeg: str, path: Path, *, dur=2.0, size="160x120",
               rate=24) -> Path:
    """Semi-transparent red source with a REAL alpha channel —
    prores 4444 carries yuva; the pipeline must multiply, not
    flatten, it."""
    import subprocess
    args = [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
            (f"color=c=red:s={size}:r={rate}:d={dur}"
             ",format=rgba,colorchannelmixer=aa=0.5"),
            "-c:v", "prores_ks", "-profile:v", "4",
            "-pix_fmt", "yuva444p10le", str(path)]
    r = subprocess.run(args, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    assert path.stat().st_size > 0
    return path


def _solid(ffmpeg: str, path: Path, color: str, *, dur=2.0,
           size="160x120", rate=24) -> Path:
    """Single-color source — an overlay lane whose pixel signature is
    unambiguous against the quarters base."""
    import subprocess
    from app.domain.media import supervise
    from app.domain import timeline_export as tx
    enc = tx.h264_encoder(ffmpeg, supervise.run)
    args = [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i",
            f"color=c={color}:s={size}:r={rate}:d={dur}",
            "-c:v", enc, "-pix_fmt", "yuv420p", str(path)]
    r = subprocess.run(args, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    assert path.stat().st_size > 0
    return path


# ── Package K — rendered shape kinds ───────────────────────────────

def test_rect_mask_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 80, 60))
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_red(_px(f, 40, 30))      # TL survives
    assert _is_dark(_px(f, 120, 30))    # TR masked out → canvas black
    assert _is_dark(_px(f, 40, 90))     # BL masked out


def test_ellipse_mask_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _ellipse(40, 30, 30, 20))
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_red(_px(f, 40, 30))          # center inside
    assert _is_dark(_px(f, 5, 5))           # TL corner outside
    assert _is_dark(_px(f, 72, 30))         # just past rx edge? no —
    # (72,30): dx=32 > rx=30 → outside
    assert _is_red(_px(f, 66, 30))          # inside ellipse


def test_polygon_mask_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"],
             _poly([(0, 0), (80, 0), (0, 60)]))   # triangle over TL
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_red(_px(f, 10, 10))          # inside triangle
    assert _is_dark(_px(f, 70, 55))         # below hypotenuse
    assert _is_dark(_px(f, 120, 90))        # BR outside


def test_bezier_mask_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _bez_circle(120, 30, 25))
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_green(_px(f, 120, 30))       # TR green inside circle
    assert _is_dark(_px(f, 120, 2))         # above circle top
    assert _is_dark(_px(f, 40, 30))         # TL outside


# ── alpha controls ─────────────────────────────────────────────────

def test_feather_decodes_soft_edge(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 80, 60),
             feather=16.0)
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    r, g, b = _px(f, 79, 30)      # inside the feather band
    assert not _is_dark((r, g, b))
    assert r < 150                # partially transparent → dimmed
    assert _is_red(_px(f, 40, 30))


def test_expansion_contraction_decode(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 40, 40),
             expansion=30.0)      # 40x40 → covers ~[0,100]x[0,80]
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_red(_px(f, 75, 30))      # beyond original edge
    assert _is_dark(_px(f, 120, 30))    # still outside
    _commit(client, pid, "mask.ops",
            {"mask_id": client.get(
                f"/api/projects/{pid}/clips/{clip['id']}/masks"
            ).json()["masks"][0]["id"],
             "operations": [{"op": "props.set",
                             "expansion": -10.0}]})
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_red(_px(f, 40, 30))      # center still covered
    assert _is_red(_px(f, 30, 30))      # inside-dist 11 > 10 survives
    assert _is_dark(_px(f, 22, 30))     # contracted edge now out


def test_opacity_decodes_dimmed(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 80, 60),
             opacity=0.5)
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    r, g, _ = _px(f, 40, 30)
    assert 60 < r < 170 and g < 90      # half red over black


def test_inversion_decodes_hole(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 80, 60),
             inverted=True)
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_dark(_px(f, 40, 30))     # TL punched out
    assert _is_green(_px(f, 120, 30))   # TR survives


# ── ordered stacks ─────────────────────────────────────────────────

def test_add_stack_union_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 80, 60))
    _mk_mask(client, pid, clip["id"], _rect(120, 30, 80, 60),
             op="add")
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_red(_px(f, 40, 30))
    assert _is_green(_px(f, 120, 30))   # second rect reveals TR green
    assert _is_dark(_px(f, 40, 90))


def test_subtract_stack_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(80, 60, 160, 120))  # all
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 80, 60),
             op="subtract")                                    # cut TL
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_dark(_px(f, 40, 30))     # TL cut away
    assert _is_green(_px(f, 120, 30))   # TR survives


def test_intersect_stack_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(60, 30, 120, 60))  # x<120
    _mk_mask(client, pid, clip["id"], _rect(100, 30, 120, 60),
             op="intersect")                                  # x>40
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_dark(_px(f, 20, 30))     # outside second rect
    assert _is_dark(_px(f, 140, 30))    # outside first rect
    assert _is_red(_px(f, 70, 30))      # overlap band (40..120)


# ── animation + tracking ───────────────────────────────────────────

def test_animated_geometry_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 60, 40),
             animation={"geometry": [
                 {"id": "g0", "frame": 0, "interp": "linear",
                  "shape": _rect(40, 30, 60, 40)},
                 {"id": "g1", "frame": 24, "interp": "linear",
                  "shape": _rect(120, 30, 60, 40)}]})
    out, _ = _render(client, pid, tid)
    f0 = _frame(out, 0)
    assert _is_red(_px(f0, 40, 30))     # at TL window start
    f47 = _frame(out, 47)
    assert _is_green(_px(f47, 120, 30))  # moved onto TR green
    assert _is_dark(_px(f47, 40, 30))    # vacated TL dark


def test_tracking_bound_mask_follows(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    _commit(client, pid, "track.create",
            {"kind": "point",
             "source_asset_id": asset["id"],
             "clip_id": clip["id"],
             "anchor": {"frame": 0, "point": [40, 30]}})
    trk = client.get(f"/api/projects/{pid}/tracks").json()[0]
    # drive the tracked point right by frame 24
    _commit(client, pid, "track.ops",
            {"track_id": trk["id"],
             "operations": [{"op": "trk.correct", "frame": 24,
                             "geometry": {"point": [120.0, 30.0]}}]})
    m = _mk_mask(client, pid, clip["id"], _rect(40, 30, 60, 40))
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": trk["id"],
                             "ref_frame": 0, "ref_pos": [40.0, 30.0],
                             "mode": "translate"}]})
    out, _ = _render(client, pid, tid)
    f0 = _frame(out, 0)
    assert _is_red(_px(f0, 40, 30))     # bound at ref
    f40 = _frame(out, 40)
    assert _is_green(_px(f40, 120, 30))  # followed to TR
    assert _is_dark(_px(f40, 40, 30))


def test_lost_policy_hold_last_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    _commit(client, pid, "track.create",
            {"kind": "point",
             "source_asset_id": asset["id"],
             "clip_id": clip["id"],
             "anchor": {"frame": 0, "point": [40, 30]}})
    trk = client.get(f"/api/projects/{pid}/tracks").json()[0]
    # lost at 12, observed again at 24 — bridge_lost defaults false
    _commit(client, pid, "track.ops",
            {"track_id": trk["id"],
             "operations": [
                 {"op": "trk.mark", "frame": 12, "kind": "lost"},
                 {"op": "trk.correct", "frame": 24,
                  "geometry": {"point": [120.0, 30.0]}}]})
    m = _mk_mask(client, pid, clip["id"], _rect(40, 30, 60, 40))
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": trk["id"],
                             "ref_frame": 0, "ref_pos": [40.0, 30.0],
                             "mode": "translate",
                             "lost_policy": "hold_last"}]})
    out, _ = _render(client, pid, tid)
    f14 = _frame(out, 14)               # inside the lost gap
    assert _is_red(_px(f14, 40, 30))    # held at the frame-0 position
    assert _is_dark(_px(f14, 120, 30))


def test_lost_policy_refuse_fails_job(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, asset = _setup(client, dev_ffmpeg, tmp_path)
    _commit(client, pid, "track.create",
            {"kind": "point",
             "source_asset_id": asset["id"],
             "clip_id": clip["id"],
             "anchor": {"frame": 0, "point": [40, 30]}})
    trk = client.get(f"/api/projects/{pid}/tracks").json()[0]
    _commit(client, pid, "track.ops",
            {"track_id": trk["id"],
             "operations": [{"op": "trk.mark", "frame": 12,
                             "kind": "lost"}]})
    m = _mk_mask(client, pid, clip["id"], _rect(40, 30, 60, 40))
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": trk["id"],
                             "ref_frame": 0, "ref_pos": [40.0, 30.0],
                             "mode": "translate",
                             "lost_policy": "refuse"}]})
    _out, _ = _render(client, pid, tid, expect="failed")


def test_manual_correction_decodes(client, dev_ffmpeg, tmp_path):
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    m = _mk_mask(client, pid, clip["id"], _rect(40, 30, 60, 40))
    # authored animation keeps the rect at TL; a single correction
    # key at frame 10 shrinks it to the TR corner for that frame only
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [
                 {"op": "key.add", "channel": "geometry", "frame": 0,
                  "id": "k0", "interp": "hold",
                  "shape": _rect(40, 30, 60, 40)},
                 {"op": "key.add", "channel": "geometry", "frame": 11,
                  "id": "k1", "interp": "hold",
                  "shape": _rect(40, 30, 60, 40)},
                 {"op": "correct", "frame": 10, "id": "kc",
                  "shape": _rect(120, 30, 40, 30)}]})
    out, _ = _render(client, pid, tid)
    f10 = _frame(out, 10)
    assert _is_green(_px(f10, 120, 30))   # corrected → TR visible
    assert _is_dark(_px(f10, 40, 30))
    f12 = _frame(out, 12)
    assert _is_red(_px(f12, 40, 30))      # restored next frame


# ── source alpha + lanes + neutrality ──────────────────────────────

def test_existing_source_alpha_multiplies(client, dev_ffmpeg,
                                          tmp_path):
    """A half-alpha red source under a full mask stays ~50% red —
    α_out = α_src·α_mask, never re-opaqued."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    src = _alpha_mov(dev_ffmpeg, tmp_path / "a.mov", dur=1.0)
    asset = _cas_video(client, pid, src, "a.mov")
    _commit(client, pid, "timeline.clip.insert",
            {"timeline_id": t["id"], "asset_id": asset["id"]})
    clip = _detail(client, pid, t["id"])["clips"][0]
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 80, 60))
    out, _ = _render(client, pid, t["id"])
    f = _frame(out, 0)
    r, g, b = _px(f, 40, 30)
    assert 60 < r < 170 and g < 90 and b < 90    # ~0.5·red survives
    assert _is_dark(_px(f, 120, 30))


def test_masked_overlay_reveals_lower_lane(client, dev_ffmpeg,
                                           tmp_path):
    """A masked overlay clip shows the base lane through its hole —
    solid-blue overlay, inverted TL window: TL = base red, TR = blue."""
    pid, tid, _, _ = _setup(client, dev_ffmpeg, tmp_path)
    ov = _track(client, pid, tid, kind="overlay", name="ov")
    b = _solid(dev_ffmpeg, tmp_path / "b.mp4", "blue", dur=2.0)
    asset2 = _cas_video(client, pid, b, "b.mp4")
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": tid, "track_id": ov["id"],
             "asset_id": asset2["id"], "start_frames": 0})
    d = _detail(client, pid, tid)
    oclip = next(c for c in d["clips"] if c["track_id"] == ov["id"])
    _mk_mask(client, pid, oclip["id"], _rect(40, 30, 80, 60),
             inverted=True)    # hole over TL
    out, _ = _render(client, pid, tid)
    f = _frame(out, 0)
    assert _is_red(_px(f, 40, 30))      # base TL shows through hole
    assert _is_blue(_px(f, 120, 30))    # overlay visible elsewhere


def test_disabled_masks_neutral(client, dev_ffmpeg, tmp_path):
    """Disabled stacks leave output identical to no masks at all —
    the legacy clip chain is preserved byte-for-byte."""
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    out0, _ = _render(client, pid, tid)
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 80, 60),
             enabled=False)
    _mk_mask(client, pid, clip["id"], _rect(120, 90, 40, 40),
             enabled=False, op="subtract")
    out1, _ = _render(client, pid, tid)
    assert hashlib.sha256(out0.read_bytes()).hexdigest() == \
        hashlib.sha256(out1.read_bytes()).hexdigest()


def test_staged_path_masks_decode(client, dev_ffmpeg, tmp_path,
                                  monkeypatch):
    """ADE_STAGE_MAX_INPUTS=2 with overlay lanes forces a real ffv1
    intermediate stage boundary; masked clips decode identically
    through the staged path."""
    pid, tid, clip, _ = _setup(client, dev_ffmpeg, tmp_path)
    _mk_mask(client, pid, clip["id"], _rect(40, 30, 80, 60))
    # two non-overlapping overlays — ever-active 3 → stage boundary
    ov = _track(client, pid, tid, kind="overlay", name="ov")
    b = _quarters(dev_ffmpeg, tmp_path / "b.mp4", dur=0.5,
                  size="160x30")
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": tid, "track_id": ov["id"],
             "asset_id": _cas_video(client, pid, b, "b.mp4")["id"],
             "start_frames": 24})
    ov2 = _track(client, pid, tid, kind="overlay", name="ov2")
    c = _quarters(dev_ffmpeg, tmp_path / "c.mp4", dur=0.5,
                  size="160x30")
    _commit(client, pid, "timeline.clip.place",
            {"timeline_id": tid, "track_id": ov2["id"],
             "asset_id": _cas_video(client, pid, c, "c.mp4")["id"],
             "start_frames": 36})
    out0, _ = _render(client, pid, tid)
    monkeypatch.setenv("ADE_STAGE_MAX_INPUTS", "2")
    out1, _ = _render(client, pid, tid)
    for n in (0, 10, 30, 47):
        f0, f1 = _frame(out0, n), _frame(out1, n)
        for xy in ((40, 30), (100, 30), (40, 90)):
            p0, p1 = _px(f0, *xy), _px(f1, *xy)
            assert max(abs(a - b) for a, b in zip(p0, p1)) <= 24, (
                f"frame {n} px {xy}: direct {p0} vs staged {p1}")
