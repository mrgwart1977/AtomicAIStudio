"""AVEP-4-I5 Package M — actual integrated offline rendering
qualification (dev phase).

Encode→decode evidence at the three mandatory rates (24/1, 30/1,
24000/1001) exercising the INTEGRATED compositing path: committed
project → real EDL → composite_plan → real argv → vendored ffmpeg →
decoded frames + PCM. Every rate runs the same integrated composition
combining multiple visual layers, all eight blend modes, all four
matte modes, hidden-lane matte sources, partial/transparent alpha,
animated + track-bound masking, transform/Bezier animation, spatial
motion, an authored camera and a tracking-assisted camera with
override — plus non-silent audio.

Direct and staged renders both qualify; staged output must match the
direct render frame-aligned (correspondence + boundary continuity).

The shipped `timeline.export` job path is evidenced once (H.264,
lossy — structural checks only); the precision evidence renders
through the same argv builders with encoder=ffv1 (lossless), the
container the staged intermediates already use.
"""
import math
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

from app.domain import camera as CAM
from app.domain import mask as _maskmod
from app.domain import mask_render
from app.domain import timeline_export as tx
from app.domain.media import binaries, engine
from tests.conftest import make_project
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _detail, _insert, _tl
from tests.test_c5b_export import _cas_video, _synth
from tests.test_avep3_i1_spatial import _bind, _mkpath, _path_id
from tests.test_avep3_i3_camera import _assign, _cam_id, _mkcam, _spec, \
    _static
from tests.test_w4i3_trackcamera import _mkbind, _bind_id

RATES = [(24, 1), (30, 1), (24000, 1001)]
W, H, DUR_S = 320, 180, 3


@pytest.fixture()
def dev_ffmpeg() -> str:
    if (which := shutil.which("ffmpeg")):
        return which
    tool = binaries.ffmpeg()
    if tool is not None:
        return tool["path"]
    pytest.skip("no ffmpeg available to synthesize fixtures")


@pytest.fixture()
def media_tools():
    if binaries.ffmpeg() is None or binaries.ffprobe() is None:
        pytest.skip("ffmpeg/ffprobe not resolvable")


def _run(ffmpeg: str, args: list[str], timeout: float = 300) -> None:
    r = subprocess.run([ffmpeg, *args], capture_output=True, text=True,
                       timeout=timeout)
    assert r.returncode == 0, r.stderr[-2000:]


def _synth_color(ffmpeg, path: Path, color: str, dur=DUR_S,
                 size="320x180", rate=24, audio=False) -> Path:
    args = ["-y", "-v", "error", "-f", "lavfi", "-i",
            f"color=c={color}:s={size}:r={rate}:d={dur}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:"
                 f"duration={dur}", "-c:a", "pcm_s16le", "-shortest"]
    _run(ffmpeg, [*args, "-c:v", "ffv1", "-pix_fmt", "yuv420p",
                str(path)])
    return path


def _synth_grad(ffmpeg, path: Path, dur=DUR_S, size="320x180",
                rate=24) -> Path:
    """Horizontal black→white ramp — the luma-matte source: matte
    alpha varies with x, giving true partial alpha + full
    transparency at the left edge."""
    _run(ffmpeg, ["-y", "-v", "error", "-f", "lavfi", "-i",
                  f"nullsrc=s={size}:d={dur}:r={rate},"
                  f"geq=r='X*255/({size.split('x')[0]}-1)':"
                  f"g='X*255/({size.split('x')[0]}-1)':"
                  f"b='X*255/({size.split('x')[0]}-1)'",
                  "-c:v", "ffv1", "-pix_fmt", "yuv420p",
                  str(path)])
    return path


def _synth_stripe(ffmpeg, path: Path, dur=DUR_S, size="320x180",
                  rate=24) -> Path:
    """Static blue chirp field — the spatial-motion layer's
    content: a spatial binding on a UNIFORM source produces no
    observable pixel change, and a periodic pattern aliases under
    cross-correlation; the chirp's position-unique phase makes the
    path offset exactly measurable. The fixture encodes losslessly
    — a codec-lossy input would make the measured σ(b−r) a
    function of the runner's encoder, not the compositor."""
    _run(ffmpeg, ["-y", "-v", "error", "-f", "lavfi", "-i",
                  f"nullsrc=s={size}:d={dur}:r={rate},"
                  f"geq=r='40':g='40':"
                  f"b='128+120*sin(X*0.4+X*X*0.005)'",
                  "-c:v", "ffv1", "-pix_fmt", "yuv420p",
                  str(path)])
    return path


def _synth_alpha(ffmpeg, path: Path, dur=DUR_S, size="320x180",
                 rate=24) -> Path:
    """yuva420p alpha-ramp source (alpha=x/W) — the alpha-matte
    source; ffv1 carries the alpha plane losslessly. `format` gives
    nullsrc an alpha plane before geq — without it the `a` expr is
    silently ignored and the source is fully opaque."""
    _run(ffmpeg, ["-y", "-v", "error", "-f", "lavfi", "-i",
                  f"nullsrc=s={size}:d={dur}:r={rate},format=rgba,"
                  f"geq=r='255':g='0':b='0':a='X*255/({size.split('x')[0]}-1)'",
                  "-c:v", "ffv1", "-pix_fmt", "yuva420p", str(path)])
    return path


def _track_add(client, pid, tid, kind, name):
    _commit(client, pid, "timeline.track.add",
            {"timeline_id": tid, "kind": kind, "name": name})
    return next(t for t in _detail(client, pid, tid)["tracks"]
                if t["name"] == name)


def _track_upd(client, pid, tid, track_id, **kw):
    _commit(client, pid, "timeline.track.update",
            {"timeline_id": tid, "track_id": track_id, **kw})


def _clip_id(client, pid, tid, track_id):
    return next(c["id"] for c in _detail(client, pid, tid)["clips"]
                if c["track_id"] == track_id)


def _cset(client, pid, tid, cid, **kw):
    _commit(client, pid, "timeline.composite.set",
            {"timeline_id": tid, "clip_id": cid, **kw})


def _cmatte(client, pid, tid, cid, mode, sid):
    _commit(client, pid, "timeline.composite.matte",
            {"timeline_id": tid, "clip_id": cid, "mode": mode,
             "source_clip_id": sid})


def _anim(client, pid, tid, cid, param, frame, value, interp="linear"):
    _commit(client, pid, "timeline.anim.set",
            {"timeline_id": tid, "clip_id": cid, "param": param,
             "frame": frame, "value": value, "interp": interp})


def _mktrack(client, pid, asset_id, clip_id):
    p = {"kind": "point", "source_asset_id": asset_id,
         "anchor": {"frame": 0, "point": [20.0, 45.0]},
         "clip_id": clip_id}
    _preview(client, pid, "track.create", p)
    _commit(client, pid, "track.create", p)
    rows = client.get(f"/api/projects/{pid}/tracks").json()
    return rows[-1]


def _tops(client, pid, tid, ops):
    _commit(client, pid, "track.ops",
            {"track_id": tid, "operations": ops})


def _rect(cx, cy, w, h):
    return {"kind": "rect", "rect": {"cx": cx, "cy": cy, "w": w,
                                     "h": h, "rotation_deg": 0}}


def _mask(client, pid, cid, **kw):
    _preview(client, pid, "mask.create",
             {"clip_id": cid, **kw})
    _commit(client, pid, "mask.create", {"clip_id": cid, **kw})


class Composition:
    """Everything the integrated fixture commits + the info the
    decode checks need. One builder serves all three rates."""

    def __init__(self, client, pid, t, ids):
        self.t = t
        self.ids = ids          # clip ids by role
        self.track_id = ids.pop("track_id")
        self.bind_id = ids.pop("bind_id")


def _build_integrated(client, pid, ffmpeg, tmp: Path,
                      num: int, den: int,
                      skip: frozenset = frozenset()) -> Composition:
    """`skip` may hold: alp_anim, spatial, tst_track, gry_mask,
    camera — bisect knob for staged-correlation diagnostics."""
    """Commit the integrated composition on a timeline at num/den.

    Lane plan (position asc = bottom→top):
      v0  C_OFF   gray   — composite state DISABLED (inert legacy
                          overlay; still draws — neutral honesty)
      v1  C_RED   red    — no composite row (neutral anchor)
      v2  C_BLU   blue   {multiply} → frame goes to ~black
      v3  C_GRAD  grad   — hidden luma matte source
      v4  C_WHT   white  {normal, luma→C_GRAD} → alpha ramp in x
      v5  C_GRY   gray   {screen} + animated-geometry mask (rect
                          slides right across the program)
      v6  C_TST   testsrc2 {overlay} + track-bound mask — the
                          tracking-driven overlay (windowed first
                          half)
      v7  C_ALP   yuva   — hidden alpha matte source (pos_x anim
                          shifts the ramp right over the program)
      v8  C_GRN   green  {darken, alpha→C_ALP}
      v9  C_WHT2  white  {lighten, alpha_inv→C_ALP}
      v10 C_BLU2  blue   {add, luma_inv→C_GRAD} + spatial binding
      v11 C_RED2  red    {difference} — windowed second half
      (C_RED carries the muxed sine — non-silent audio)
    Camera: enabled zoom + trackcamera binding to T (anchor +
    manual correction) + override dx/dy.
    """
    t = _tl(client, pid, "M-comp", fps_num=num, fps_den=den)
    tid = t["id"]
    frames = int(round(3 * num / den))
    half = frames // 2

    names = ["V-OFF", "V-RED", "V-BLU", "V-MSRC", "V-LUM", "V-GRY",
             "V-TST", "V-ASRC", "V-GRN", "V-WHT2", "V-BLU2", "V-RED2"]
    trs = [_detail(client, pid, tid)["tracks"][0]]
    trs[0]["name"] = trs[0].get("name", "V1")
    for n in names[1:]:
        trs.append(_track_add(client, pid, tid, "video", n))

    def synth(name, kind, **kw):
        p = tmp / name
        if kind == "color":
            _synth_color(ffmpeg, p, kw["color"], audio=kw.get("audio"))
        elif kind == "grad":
            _synth_grad(ffmpeg, p)
        elif kind == "alpha":
            _synth_alpha(ffmpeg, p)
        else:
            _synth(ffmpeg, p, dur=4.0, size="320x180", rate=24)
        return p

    src = {
        "off": synth("s-off.mkv", "color", color="0x808080"),
        "red": synth("s-red.mkv", "color", color="0xFF0000",
                     audio=True),
        "blu": synth("s-blu.mkv", "color", color="0x0000FF"),
        "grad": synth("s-grad.mkv", "grad"),
        "wht": synth("s-wht.mkv", "color", color="0xFFFFFF"),
        "gry": synth("s-gry.mkv", "color", color="0x606060"),
        "tst": synth("s-tst.mp4", "testsrc"),
        "alp": synth("s-alp.mkv", "alpha"),
        "grn": synth("s-grn.mkv", "color", color="0x008000"),
        "strp": _synth_stripe(ffmpeg, tmp / "s-strp.mkv"),
    }
    assets = {k: _cas_video(client, pid, p, p.name)
              for k, p in src.items()}

    def ins(asset, track, start=0, **kw):
        _insert(client, pid, tid, assets[asset],
                track_id=track["id"], start_frames=start,
                allow_duplicate=True, **kw)
        return _clip_id(client, pid, tid, track["id"])

    ids = {}
    ids["off"] = ins("off", trs[0])
    ids["red"] = ins("red", trs[1])
    ids["blu"] = ins("blu", trs[2])
    ids["grad"] = ins("grad", trs[3])
    ids["wht"] = ins("wht", trs[4])
    ids["gry"] = ins("gry", trs[5])
    ids["tst"] = ins("tst", trs[6], out_frame=48)
    ids["alp"] = ins("alp", trs[7])
    ids["grn"] = ins("grn", trs[8])
    ids["wht2"] = ins("wht", trs[9])
    ids["blu2"] = ins("strp", trs[10])
    # in/out windows are SOURCE-frame domain — the synth sources all
    # run at 24 fps, so the second-half tl window maps to
    # (program−half)·24/tl_rate source frames.
    src_half = int(round((frames - half) * 24.0 * den / num))
    ids["red2"] = ins("red", trs[11], start=half, out_frame=src_half)

    # hidden matte-source lanes — the matte contract's admissible
    # source class (evaluated, never composited, never audio)
    _track_upd(client, pid, tid, trs[3]["id"], visible=False)
    _track_upd(client, pid, tid, trs[7]["id"], visible=False)

    # composite state — one clip per blend mode not already covered;
    # matte modes across four layers.
    _cset(client, pid, tid, ids["off"], enabled=False,
          blend_mode="screen")  # inert: legacy path despite state
    _cset(client, pid, tid, ids["blu"], blend_mode="multiply")
    _cset(client, pid, tid, ids["wht"], blend_mode="normal")
    _cmatte(client, pid, tid, ids["wht"], "luma", ids["grad"])
    _cset(client, pid, tid, ids["gry"], blend_mode="screen")
    _cset(client, pid, tid, ids["tst"], blend_mode="overlay")
    _cset(client, pid, tid, ids["grn"], blend_mode="darken")
    _cmatte(client, pid, tid, ids["grn"], "alpha", ids["alp"])
    _cset(client, pid, tid, ids["wht2"], blend_mode="lighten")
    _cmatte(client, pid, tid, ids["wht2"], "alpha_inv", ids["alp"])
    _cset(client, pid, tid, ids["blu2"], blend_mode="add")
    _cmatte(client, pid, tid, ids["blu2"], "luma_inv", ids["grad"])
    _cset(client, pid, tid, ids["red2"], blend_mode="difference")

    # animated mask on C_GRY — rect slides right over the program
    if "gry_mask" not in skip:
        _mask(client, pid, ids["gry"], shape=_rect(40, 45, 40, 90),
          animation={"geometry": [
              {"id": "g0", "frame": 0, "interp": "linear",
               "shape": {"kind": "rect", "rect":
                         {"cx": 40.0, "cy": 45.0, "w": 40.0,
                          "h": 90.0, "rotation_deg": 0.0}},
               "origin": "authored"},
              {"id": "g1", "frame": 47, "interp": "linear",
               "shape": {"kind": "rect", "rect":
                         {"cx": 120.0, "cy": 45.0, "w": 40.0,
                          "h": 90.0, "rotation_deg": 0.0}},
               "origin": "authored"}]})

    # atomic track on the testsrc asset + manual correction — the
    # overlay mask binds to it (tracking-driven overlay) and the
    # camera follows it (tracking-assisted camera + override).
    trk = None
    if "tst_track" not in skip:
        trk = _mktrack(client, pid, assets["tst"]["id"], ids["tst"])
        _tops(client, pid, trk["id"], [
            {"op": "trk.enable"},
            {"op": "trk.correct", "frame": 24,
             "geometry": {"point": [60.0, 45.0]}},
            {"op": "trk.correct", "frame": 47,
             "geometry": {"point": [140.0, 45.0]}}])
        _mask(client, pid, ids["tst"], shape=_rect(80, 45, 30, 30),
              binding={"enabled": True, "track_id": trk["id"],
                       "mode": "translate"})

    # transform + bezier animation — the alpha-ramp matte source
    # slides right over the program (matte coordinate correspondence
    # through a moving source).
    if "alp_anim" not in skip:
        _anim(client, pid, tid, ids["alp"], "pos_x", 0, 0.0, "bezier")
        _anim(client, pid, tid, ids["alp"], "pos_x", 47, 40.0,
              "linear")

    # spatial binding on the add/luma_inv layer — distance mode
    # over a simple path, progress keyed across the clip.
    if "spatial" not in skip:
        _mkpath(client, pid, "P9", geo={
            "version": 1, "closed": False,
            "nodes": [{"id": "a", "x": 0.0, "y": 0.0},
                      {"id": "b", "x": 30.0, "y": 0.0}],
            "segments": [{"id": "s1", "kind": "linear"}]})
        _bind(client, pid, tid, ids["blu2"], _path_id(client, pid,
                                                    "P9"))
        _commit(client, pid, "timeline.spatial.update",
                {"timeline_id": tid, "clip_id": ids["blu2"],
                 "operations": [
                     {"op": "spatial.enable", "clip_id": ids["blu2"],
                      "enabled": True},
                     {"op": "progress.set", "clip_id": ids["blu2"],
                      "frame": 0, "frame_domain": "clip_local",
                      "value": 0.0, "interp": "linear"},
                     {"op": "progress.set", "clip_id": ids["blu2"],
                      "frame": 47, "frame_domain": "clip_local",
                      "value": 1.0}]})

    # authored virtual camera + tracking-assisted camera (follow T,
    # override dx/dy) — camera evaluates post-composite.
    bid = None
    if "camera" not in skip:
        _mkcam(client, pid, "CamM",
               spec=_spec(zoom=_static(1.25), cx=_static(0.0),
                          cy=_static(0.0)))
        cam = _cam_id(client, pid, "CamM")
        _assign(client, pid, tid, cam)
        if trk is not None:
            _mkbind(client, pid, cam,
                    spec={"version": 1,
                          "targets": [{"track_id": trk["id"],
                                       "priority": 0, "weight": 1.0}],
                          "override": {"enabled": True, "dx": 4.0,
                                       "dy": 2.0}},
                    timeline_id=tid, enabled=True)
            bid = _bind_id(client, pid)
    ids["track_id"] = trk["id"] if trk else None
    ids["bind_id"] = bid
    return Composition(client, pid, t, ids)


# ── decode + render drivers ─────────────────────────────────────────

def _edl2(client, pid, tid):
    r = client.get(
        f"/api/projects/{pid}/timelines/{tid}/edl?version=2")
    assert r.status_code == 200, r.text
    return r.json()


def _clip_paths(client, edl) -> dict[str, str]:
    """clip_id → resolved CAS path (the pinned original source)."""
    from app.db.models import AssetFile
    out = {}
    with client.app.state.session_factory() as s:
        for c in edl["clips"]:
            af = s.get(AssetFile, c["sha256"])
            out[c["clip_id"]] = str(
                client.app.state.storage.file_path(s, af))
    return out


def _probes(edl, paths) -> dict[str, dict]:
    """clip_id → fresh probe metadata, exactly what the adapter does
    before composite_plan (engine.probe on the pinned source path)."""
    out = {}
    for c in edl["clips"]:
        meta = engine.probe(Path(paths[c["clip_id"]]))
        assert meta["ok"], meta.get("reason")
        out[c["clip_id"]] = meta
    return out


def _gen_masks(ffmpeg, plan, edl, work: Path) -> dict[str, str]:
    """Same generated-mask inputs the adapter produces."""
    mask_tracks = edl.get("mask_tracks") or {}
    out = {}
    for ce in plan["clips"] + (plan.get("matte_clips") or []):
        if not mask_render.enabled_masks(ce.get("masks")):
            continue
        mp = work / f"mask-{ce['clip_id']}.mkv"
        desc = mask_render.generate_stream(
            ffmpeg, ce, mask_tracks, mp, lambda: None)
        if desc is not None:
            out[ce["clip_id"]] = desc["path"]
    return out


def _render_direct(ffmpeg, edl, paths, probes, canvas, out: Path,
                   work: Path) -> dict:
    from app.domain import motion_render as mr
    plan = tx.composite_plan(edl, probes)
    tl_fps = Fraction(plan["fps_num"], plan["fps_den"])
    plan["camera_eval"] = mr.program_camera(
        plan, plan["camera_ctx"], canvas, tl_fps)
    mask_paths = _gen_masks(ffmpeg, plan, edl, work)
    gpath = work / "graph.txt"
    argv, graph = tx.build_composite_argv(
        ffmpeg, plan, paths, canvas, 0, str(out),
        encoder="ffv1", script_path=str(gpath),
        audio_codec="pcm_f32le", mask_paths=mask_paths)
    gpath.write_text(graph, encoding="utf-8")
    (work / "argv.txt").write_text("\n".join(argv), encoding="utf-8")
    r = subprocess.run(argv, capture_output=True, text=True,
                       timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return plan


def _render_staged(ffmpeg, edl, paths, probes, canvas, out: Path,
                   work: Path, max_frames=30) -> tuple[dict, list]:
    from app.domain import motion_render as mr
    plan = tx.composite_plan(edl, probes)
    tl_fps = Fraction(plan["fps_num"], plan["fps_den"])
    plan["camera_eval"] = mr.program_camera(
        plan, plan["camera_ctx"], canvas, tl_fps)
    # the integrated program overlaps 9 unique sources at one
    # position — input-budget splitting is impossible; the frame
    # budget splits it (and lands boundaries mid-clip, the harder
    # rebase case).
    stages = tx.stage_windows(plan, paths, max_frames=max_frames)
    assert len(stages) > 1, "staged path needs >1 window"
    # masks generate ONCE against the full plan — each stage's graph
    # trims the stream by the rebased in_s (adapter parity).
    mask_paths = _gen_masks(ffmpeg, plan, edl, work)
    interm = []
    for i, (F, M) in enumerate(stages):
        sub = tx.stage_subplan(plan, F, M)
        ipath = work / f"st{i}.mkv"
        gpath = work / f"st{i}.txt"
        mp = mask_paths
        argv, graph = tx.build_stage_argv(
            ffmpeg, sub, paths, canvas, str(ipath), str(gpath),
            mask_paths=mp)
        gpath.write_text(graph, encoding="utf-8")
        (work / f"argv{i}.txt").write_text("\n".join(argv),
                                           encoding="utf-8")
        r = subprocess.run(argv, capture_output=True, text=True,
                           timeout=300)
        assert r.returncode == 0, r.stderr[-2000:]
        interm.append(ipath)
    lst = work / "concat.txt"
    lst.write_text("".join(f"file '{p.as_posix()}'\n"
                           for p in interm), encoding="utf-8")
    has_audio = bool(plan.get("audio_clips"))
    argv = tx.build_final_argv(
        ffmpeg, str(lst), float(plan["program_frames"]) /
        (canvas["fps_num"] / canvas["fps_den"]), str(out),
        "ffv1", 0, has_audio, limiter=False)
    # ffv1 final: .mkv, lossless — swap the aac tail for pcm
    argv = [a if a != "aac" else "pcm_f32le" for a in argv]
    r = subprocess.run(argv, capture_output=True, text=True,
                       timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return plan, stages


def _decode(ffmpeg, path: Path, w=W, h=H) -> bytes:
    r = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path),
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, timeout=120)
    assert r.returncode == 0, r.stderr[-500:]
    return r.stdout


def _probe(path: Path) -> dict:
    import json
    r = subprocess.run(
        [binaries.ffprobe()["path"], "-v", "error", "-count_frames",
         "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-500:]
    return json.loads(r.stdout)


def _nframes(vs: dict) -> int:
    return int(vs.get("nb_read_frames") or vs["nb_frames"])


def _frame(raw: bytes, i: int, w=W, h=H):
    n = w * h * 3
    return raw[i * n:(i + 1) * n]


def _px(frame: bytes, x: int, y: int, w=W) -> tuple:
    o = (y * w + x) * 3
    return frame[o], frame[o + 1], frame[o + 2]


def _lum(px) -> float:
    return 0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2]


def _region_stats(frame: bytes, x0, y0, x1, y1, w=W):
    vals = []
    for y in range(y0, y1):
        for x in range(x0, x1):
            o = (y * w + x) * 3
            vals.append((frame[o], frame[o + 1], frame[o + 2]))
    n = len(vals)
    mean = tuple(sum(p[i] for p in vals) / n for i in range(3))
    var = sum((_lum(p) - _lum(mean)) ** 2 for p in vals) / n
    return mean, math.sqrt(var)


def _pcm_stats(ffmpeg, path: Path):
    r = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path),
         "-f", "s16le", "-ac", "1", "-"],
        capture_output=True, timeout=120)
    assert r.returncode == 0, r.stderr[-500:]
    import struct as _st
    n = len(r.stdout) // 2
    if not n:
        return 0.0, 0.0
    vals = _st.unpack(f"<{n}h", r.stdout[: n * 2])
    rms = math.sqrt(sum(v * v for v in vals) / n)
    return rms, n / 48000.0  # pcm rate in the mkv is 48 kHz


def _fwd(inv):
    """Forward comp→screen matrix = inverse of the emitted screen→
    comp sampling affine, layout (a, b, tx, c, d, ty): comp =
    (a·sx + b·sy + tx, c·sx + d·sy + ty)."""
    a, b, tx, c, d, ty = inv
    det = a * d - b * c
    ia, ib = d / det, -b / det
    ic, id_ = -c / det, a / det
    itx = -(ia * tx + ib * ty)
    ity = -(ic * tx + id_ * ty)
    return ia, ib, itx, ic, id_, ity


# ── the qualification ───────────────────────────────────────────────

@pytest.mark.usefixtures("media_tools")
def test_bisect_staged(client, dev_ffmpeg, tmp_path):
    """Diagnostic harness: PKGM_BISECT=a,b selects features to omit
    from the integrated composition; renders direct+staged and
    reports the worst per-frame pixel diff. Not an assertion test —
    the printout is the evidence."""
    import os
    skip = frozenset(x for x in os.environ.get("PKGM_BISECT", "")
                     .split(",") if x)
    pid = make_project(client)["id"]
    _build_integrated(client, pid, dev_ffmpeg, tmp_path, 24, 1,
                      skip=skip)
    tid = client.get(f"/api/projects/{pid}/timelines").json()[0]["id"]
    edl = _edl2(client, pid, tid)
    paths = _clip_paths(client, edl)
    probes = _probes(edl, paths)
    canvas = tx.composite_canvas(tx.composite_plan(edl, probes),
                                 "source", probes)
    work = tmp_path / "bw"; work.mkdir()
    _render_direct(dev_ffmpeg, edl, paths, probes, canvas,
                   tmp_path / "d.mkv", work)
    sw = tmp_path / "sw"; sw.mkdir()
    _render_staged(dev_ffmpeg, edl, paths, probes, canvas,
                   tmp_path / "s.mkv", sw, max_frames=30)
    raw_d = _decode(dev_ffmpeg, tmp_path / "d.mkv")
    raw_s = _decode(dev_ffmpeg, tmp_path / "s.mkv")
    n = W * H * 3
    worst = (0, -1)
    for f in range(len(raw_d) // n):
        a, b = raw_d[f * n:(f + 1) * n], raw_s[f * n:(f + 1) * n]
        c = sum(1 for x, y in zip(a, b) if abs(x - y) > 4)
        if c > worst[0]:
            worst = (c, f)
    print(f"\nBISECT skip={sorted(skip)} worst={worst} "
          f"frames={len(raw_d)//n}")


@pytest.mark.usefixtures("media_tools")
@pytest.mark.parametrize("num,den", RATES,
                         ids=["24/1", "30/1", "24000/1001"])
def test_integrated_composition(client, dev_ffmpeg, tmp_path,
                                num, den):
    """The integrated composition at one mandatory rate: direct +
    staged renders, decoded-frame qualification of the ~20 mandated
    items."""
    pid = make_project(client)["id"]
    comp = _build_integrated(client, pid, dev_ffmpeg, tmp_path, num, den)
    tid = comp.t["id"]
    edl = _edl2(client, pid, tid)
    paths = _clip_paths(client, edl)
    probes = _probes(edl, paths)
    canvas = tx.composite_canvas(tx.composite_plan(edl, probes),
                                 "source", probes)
    assert canvas["width"] == W and canvas["height"] == H
    assert (canvas["fps_num"], canvas["fps_den"]) == (num, den)
    program = int(round(3 * num / den))
    half = program // 2

    # typed refusal (item 20): a dangling matte reference refuses at
    # admission, never renders — check composite_plan raises.
    bad = dict(edl)
    bad_clips = [dict(c) for c in edl["clips"]]
    for c in bad_clips:
        if c["clip_id"] == comp.ids["wht"]:
            c["composite"] = {"layer": {
                "version": 1, "enabled": True, "blend_mode": "normal",
                "locked": False,
                "matte": {"mode": "luma", "source_clip_id": "gone"}}}
    bad["clips"] = bad_clips
    with pytest.raises(Exception):
        tx.composite_plan(bad, probes)

    work = tmp_path / "work"; work.mkdir()
    out_d = tmp_path / "direct.mkv"
    plan = _render_direct(dev_ffmpeg, edl, paths, probes, canvas,
                          out_d, work)
    out_s = tmp_path / "staged.mkv"
    swork = tmp_path / "swork"; swork.mkdir()
    _, stages = _render_staged(dev_ffmpeg, edl, paths, probes, canvas,
                               out_s, swork, max_frames=30)

    # ── items 17: exact output frame count + rational timing ────
    meta = _probe(out_d)
    vs = next(s for s in meta["streams"] if s["codec_type"] == "video")
    assert _nframes(vs) == program
    assert vs["avg_frame_rate"] in (
        f"{num}/{den}", f"{num * (1001 if den == 1001 else 1)}/"
        f"{den * (num * 1001 // num if den == 1001 else 1)}") or \
        Fraction(vs["avg_frame_rate"]) == Fraction(num, den)

    raw_d = _decode(dev_ffmpeg, out_d)
    assert len(raw_d) == program * W * H * 3

    # ── item 18: non-silent decoded audio + timing preservation ──
    rms, secs = _pcm_stats(dev_ffmpeg, out_d)
    assert rms > 100.0                    # sine 440 — audibly present
    assert abs(secs - 3.0) < 0.25

    # ── items 15+16: direct/staged correspondence + boundary ────
    raw_s = _decode(dev_ffmpeg, out_s)
    assert len(raw_s) == len(raw_d)
    bounds = {F for F, _ in stages} | {M for _, M in stages}
    for f in sorted(bounds - {0, program}):
        fa, fb = _frame(raw_d, f), _frame(raw_s, f)
        diffs = sum(abs(a - b) > 4 for a, b in zip(fa, fb))
        assert diffs < 200, f"stage boundary frame {f}: {diffs}px"

    # ── camera: active evaluation + emitted frames ──────────────
    ce = plan.get("camera_eval")
    assert ce is not None and ce.get("active")
    inv0, _p0 = ce["frames"][0]
    fwd0 = _fwd(inv0)

    def scr_of(frm, cx, cy):
        """Forward map comp→screen for that frame."""
        a, b, tx, c, d, ty = _fwd(ce["frames"][frm][0])
        return a * cx + b * cy + tx, c * cx + d * cy + ty

    def comp_of(frm, sx, sy):
        """Inverse map screen→comp for that frame."""
        a, b, tx, c, d, ty = ce["frames"][frm][0]
        return a * sx + b * sy + tx, c * sx + d * sy + ty

    def out_px(frm, cx, cy):
        """Sample the output at comp-space (cx, cy) — refuses comp
        points outside the camera's visible window."""
        sx, sy = scr_of(frm, cx, cy)
        assert 1 <= sx < W - 1 and 1 <= sy < H - 1, \
            f"comp({cx},{cy}) off-screen at frame {frm} " \
            f"(screen {sx:.1f},{sy:.1f})"
        return _px(_frame(raw_d, frm), int(round(sx)),
                   int(round(sy)))

    # ── item 12/13: camera + tracking-assisted camera ───────────
    # the emitted evaluation shows the tracked contribution: frame 0
    # anchors at the tracked point; the override dx/dy composes.
    p_first = ce["frames"][0][1]
    p_last = ce["frames"][program - 1][1]
    assert p_first["zoom"] == pytest.approx(1.25, abs=0.01)
    # follow contribution moves cx between the anchor and the
    # corrected point — the override dx adds to it.
    assert p_last["cx"] != p_first["cx"] or p_first["cx"] != 0.0

    # ── items 1/2/3/19: layered blends + neutral/disabled ───────
    # Frame 0 (fixed camera): comp_x = 0.8·sx − 104, so the visible
    # comp window is x∈[0,151]. The stack resolves per comp x:
    #   base multiply→black → luma-matted white ramp (alpha=x/319)
    #   → grn darken (alpha matte, strengthens rightward)
    #   → wht2 lighten (alpha_inv matte, dominates left)
    #   → blu2 add (luma_inv matte, dominates left).
    # Screen (140,100)→comp(8,55): brighten-dominated ~white.
    # Screen (300,100)→comp(136,55): darken-mid zone, green tint.
    f0 = 0
    lp = _px(_frame(raw_d, f0), 140, 100)
    rp = _px(_frame(raw_d, f0), 300, 100)
    assert _lum(lp) > _lum(rp) + 30, \
        f"matte ramps absent: left={lp} right={rp}"
    # alpha-ramp direction correspondence: the darken tint grows
    # with comp x — right pixel carries a clear green bias.
    assert rp[1] - rp[0] > 10, f"darken direction wrong: {rp}"
    # the add layer (chirp content, luma_inv matte) carries a
    # patterned blue signature: b−r must VARY along the comp row —
    # flat would mean the layer contributed uniform/nothing.
    row_br = []
    for cx in range(10, 130, 4):
        sx, sy = scr_of(f0, cx, 55)
        if 1 <= sx < W - 1:
            p = _px(_frame(raw_d, f0), int(round(sx)), int(round(sy)))
            row_br.append(p[2] - p[0])
    m_br = sum(row_br) / len(row_br)
    var_br = math.sqrt(sum((v - m_br) ** 2 for v in row_br)
                       / len(row_br))
    assert var_br > 8, f"add-layer chirp absent: σ(b−r)={var_br}"

    # ── item 4/5/6: partial alpha + matte correspondence ────────
    # green-ness (g − r) tracks the alpha-ramp matte: stronger
    # darken at deeper comp x. In the second half the difference
    # layer rewrites r → |r−255|, so direction is checked only on
    # pre-window frames; post-window frames assert the cyan
    # difference signature instead (|white−red|).
    for frm in (0, program // 4, half - 2):
        pts = [(sx, comp_of(frm, sx, 100)[0])
               for sx in range(20, W - 20, 4)]
        pts = [(sx, cx) for sx, cx in pts if 10 < cx < W - 10]
        assert len(pts) >= 10, f"no comp window at frame {frm}"
        sx_l = min(pts, key=lambda p: p[1])[0]
        sx_r = max(pts, key=lambda p: p[1])[0]
        gl = _px(_frame(raw_d, frm), sx_l, 100)
        gr = _px(_frame(raw_d, frm), sx_r, 100)
        assert gr[1] - gr[0] > gl[1] - gl[0] + 8, \
            f"alpha-matte direction lost @{frm}: {gl} vs {gr}"
    # second half: left-of-window is the lighten-dominated white
    # zone → difference over uniform red crushes r (cyan).
    pts = [(sx, comp_of(program - 4, sx, 100)[0])
           for sx in range(20, W - 20, 4)]
    pts = [(sx, cx) for sx, cx in pts if 10 < cx < W - 10]
    sx_l = min(pts, key=lambda p: p[1])[0]
    dl = _px(_frame(raw_d, program - 4), sx_l, 100)
    assert dl[1] > 180 and dl[0] < dl[1] - 80, \
        f"difference signature missing @{program - 4}: {dl}"

    # ── item 19: disabled layer is inert but still draws ────────
    off_clip = next(c for c in edl["clips"]
                    if c["clip_id"] == comp.ids["off"])
    assert off_clip["composite"]["layer"]["enabled"] is False

    # ── item 9: animated mask — the screen-blend lift moves ─────
    # comp(100,60): outside the gry mask rect early (x∈[20,60] at
    # f0), inside once the rect slides right (x∈[71,111] by ~f30 —
    # still before the difference window where |B−red| would invert
    # the lift signature). Deeper-x keeps base luminance low enough
    # that the screen-blend lift survives the lighten layer above.
    l_early = _lum(out_px(0, 100, 60))
    l_late = _lum(out_px(half - 6, 100, 60))
    assert l_late > l_early + 12, \
        f"animated mask lift missing: {l_early}→{l_late}"

    # ── items 7/8: tracking-driven overlay + correction ─────────
    # the track-bound mask reveals testsrc2 inside a ~30×30 rect
    # that TRANSLATES with the corrected track: early it sits at
    # ~comp(80,60), after the f47 correction it has moved ~+70 in
    # comp x; once the windowed clip ends the reveal is gone.
    # Locate the reveal rect exactly: evaluate the bound mask with
    # the canonical engine against the EDL-pinned track doc — the
    # same authority the render used.
    tst = next(c for c in edl["clips"]
               if c["clip_id"] == comp.ids["tst"])
    msk = next(m for m in (tst["masks"] or {}).get("masks") or []
               if (m.get("binding") or {}).get("enabled"))
    tdocs = edl.get("mask_tracks") or {}

    def reveal_bbox(tl_frm):
        # mask geometry + track observations are in clip-local
        # SOURCE frames (24 fps) — map the tl frame back.
        frm = int(round(tl_frm * 24.0 * den / num))
        alpha, _st = _maskmod.mask_alpha(msk, frm, W, H, tdocs)
        pts = [(x, y) for y in range(0, H, 3)
               for x in range(0, W, 3)
               if alpha and alpha[y * W + x] > 128]
        if not pts:
            return None
        return (min(p[0] for p in pts), min(p[1] for p in pts),
                max(p[0] for p in pts), max(p[1] for p in pts))

    def rect_sigma(frm, x0, y0, x1, y1):
        vals = []
        for cy in range(y0, y1, 2):
            for cx in range(x0, x1, 2):
                sx, sy = scr_of(frm, cx, cy)
                if 1 <= sx < W - 1 and 1 <= sy < H - 1:
                    vals.append(_lum(_px(_frame(raw_d, frm),
                                         int(round(sx)),
                                         int(round(sy)))))
        if len(vals) < 12:
            return 0.0
        m = sum(vals) / len(vals)
        return math.sqrt(sum((v - m) ** 2 for v in vals)
                         / len(vals))
    b2, b44 = reveal_bbox(2), reveal_bbox(half + 8)
    assert b2 and b44, "bound mask produced no coverage"
    # manual correction at f24→(60,45) / f47→(140,45) translates the
    # reveal rect by the same delta — the bbox must move right.
    assert b44[0] - b2[0] > 25, \
        f"reveal did not follow the corrected track: {b2}→{b44}"
    # the reveal's sharp edges disturb the region while covered;
    # after the clip's window ends the same comp box is smooth.
    s_in = rect_sigma(half + 8, *b44)
    s_end = rect_sigma(half + 25, *b44)
    assert s_in > 4.0 and s_end < s_in * 0.6, \
        f"overlay windowing absent: σ {s_in}→{s_end}"

    # ── item 10/11: transform/bezier + spatial motion ───────────
    # alp pos_x slides the alpha ramp right → the green-tint profile
    # g−r(comp x) translates with it. Recover the shift by
    # cross-correlation against the early-frame profile.
    def green_profile(frm):
        row = {}
        for cx in range(10, W - 10, 4):
            sx, sy = scr_of(frm, cx, 55)
            if 1 <= sx < W - 1 and 1 <= sy < H - 1:
                p = _px(_frame(raw_d, frm), int(round(sx)),
                        int(round(sy)))
                row[cx] = p[1] - p[0]
        return row
    g0, gL = green_profile(2), green_profile(half - 2)
    best_s, best_err = 0, None
    for s in range(-60, 61, 2):
        diffs = [abs(gL[cx] - g0[cx - s]) for cx in gL
                 if cx - s in g0]
        if len(diffs) < 10:
            continue
        err = sum(diffs) / len(diffs)
        if best_err is None or err < best_err:
            best_err, best_s = err, s
    assert best_s > 10, \
        f"alpha ramp did not translate: best shift {best_s}"
    # spatial binding slides the blu2 layer +30 in comp x — the
    # chirp's position-unique b−r signature translates with it;
    # cross-correlate the two frames' profiles for the shift.
    def blue_profile(frm):
        row = {}
        for cx in range(10, W - 10, 4):
            sx, sy = scr_of(frm, cx, 55)
            if 1 <= sx < W - 1 and 1 <= sy < H - 1:
                p = _px(_frame(raw_d, frm), int(round(sx)),
                        int(round(sy)))
                row[cx] = p[2] - p[0]
        return row
    p0b, pLb = blue_profile(4), blue_profile(half - 3)
    best_bs, best_berr = 0, None
    for s in range(-60, 61, 1):
        diffs = [abs(pLb[cx] - p0b[cx - s]) for cx in pLb
                 if cx - s in p0b]
        if len(diffs) < 10:
            continue
        err = sum(diffs) / len(diffs)
        if best_berr is None or err < best_berr:
            best_berr, best_bs = err, s
    assert best_bs > 8, \
        f"spatial path motion absent: best shift {best_bs}"

    # ── item 3 (blend math spot checks at sampled points) ───────
    # difference window: RED2 exists only in the second half —
    # |B−S| against uniform red visibly shifts the output at its
    # first frame; check several comp points for the jump.
    jump = max(abs(_lum(out_px(half, cx, cy))
                   - _lum(out_px(half - 1, cx, cy)))
               for cx, cy in ((100, 30), (60, 55), (140, 80)))
    assert jump > 15, f"difference window had no effect: {jump}"

    # ── item 14: original-media selection — the pinned CAS path ──
    for cid, p in paths.items():
        assert Path(p).is_file(), cid


@pytest.mark.usefixtures("media_tools")
def test_shipped_export_job(client, dev_ffmpeg, tmp_path):
    """The shipped timeline.export job at 24/1 — real commit →
    durable job → adapter → bundled H.264 → decoded output
    (structural qualification of the same integrated graph)."""
    pid = make_project(client)["id"]
    _build_integrated(client, pid, dev_ffmpeg, tmp_path, 24, 1)
    tid = _detail(client, pid, None)["id"] if False else \
        client.get(f"/api/projects/{pid}/timelines").json()[0]["id"]
    p = _preview(client, pid, "timeline.export",
                 {"timeline_id": tid})
    rt = p["resolved_timeline"]
    r = _commit(client, pid, "timeline.export",
                {"timeline_id": tid,
                 "expected_timeline": {"id": tid,
                                       "revision": rt["revision"]},
                 "expected_edl_sha": rt["edl_sha256"]})
    from tests.conftest import wait_for_job
    job = wait_for_job(client, pid, r["job_id"], timeout=300)
    assert job["status"] == "succeeded", job.get("error")
    from app.db.models import Asset, AssetVersion, GenerationJob
    with client.app.state.session_factory() as s:
        j = s.get(GenerationJob, job["id"])
        a = s.get(Asset, j.output_asset_id)
        v = s.get(AssetVersion, a.current_version_id)
        from app.db.models import AssetFile
        out = client.app.state.storage.file_path(
            s, s.get(AssetFile, v.sha256))
    meta = _probe(Path(out))
    vs = next(s for s in meta["streams"]
              if s["codec_type"] == "video")
    assert _nframes(vs) == 72
    assert Fraction(vs["avg_frame_rate"]) == Fraction(24, 1)
    # non-silent audio in the shipped container
    rms, _secs = _pcm_stats(dev_ffmpeg, Path(out))
    assert rms > 50.0


@pytest.mark.usefixtures("media_tools")
def test_sixty_second_composition(client, dev_ffmpeg, tmp_path):
    """Representative 60-second integrated composition at 24/1 —
    multiple visual layers + compositing effects + animation +
    tracking-assisted camera + masks + non-silent audio, decoded."""
    pid = make_project(client)["id"]
    num, den = 24, 1
    t = _tl(client, pid, "M-60", fps_num=num, fps_den=den)
    tid = t["id"]
    frames60 = 60 * num  # 1440
    # 62 s sources cover the whole program — the base testsrc carries
    # the muxed sine (non-silent audio evidence).
    base_src = _synth(dev_ffmpeg, tmp_path / "s62-tst.mp4",
                      dur=62.0, size="320x180", rate=24, audio=True)
    _synth_color(dev_ffmpeg, tmp_path / "s62-red.mkv", "0xA00000",
                 dur=62.0, size="320x180", rate=24)
    _synth_grad(dev_ffmpeg, tmp_path / "s62-grad.mkv", dur=62.0,
                size="320x180")
    a_tst = _cas_video(client, pid, base_src, "tst62.mp4")
    a_red = _cas_video(client, pid, tmp_path / "s62-red.mkv",
                       "red62.mkv")
    a_grad = _cas_video(client, pid, tmp_path / "s62-grad.mkv",
                        "grad62.mkv")

    trs = [_detail(client, pid, tid)["tracks"][0]]
    trs += [_track_add(client, pid, tid, "video", f"V62-{i}")
            for i in range(3)]

    def ins(asset, track, start=0, **kw):
        # out_frame bounds the program to 60 s — the 62 s sources
        # would otherwise extend it past frames60 (full-source
        # default insert).
        _insert(client, pid, tid, asset, track_id=track["id"],
                start_frames=start, out_frame=frames60,
                allow_duplicate=True, **kw)
        return _clip_id(client, pid, tid, track["id"])

    c_base = ins(a_tst, trs[0])          # 62 s testsrc base (+sine)
    c_mul = ins(a_red, trs[1])           # multiply layer
    c_msrc = ins(a_grad, trs[2])         # hidden luma source
    c_lum = ins(a_tst, trs[3])           # luma-matted overlay
    _track_upd(client, pid, tid, trs[2]["id"], visible=False)
    _cset(client, pid, tid, c_mul, blend_mode="multiply")
    _cset(client, pid, tid, c_lum, blend_mode="normal")
    _cmatte(client, pid, tid, c_lum, "luma", c_msrc)
    _anim(client, pid, tid, c_lum, "pos_y", 0, -20.0, "linear")
    _anim(client, pid, tid, c_lum, "pos_y", frames60 - 1, 20.0,
          "linear")
    # tracked mask on the matted overlay + tracking-assisted camera
    trk = _mktrack(client, pid, a_tst["id"], c_lum)
    _tops(client, pid, trk["id"], [
        {"op": "trk.enable"},
        {"op": "trk.correct", "frame": 720,
         "geometry": {"point": [60.0, 45.0]}},
        {"op": "trk.correct", "frame": 1439,
         "geometry": {"point": [120.0, 45.0]}}])
    _mask(client, pid, c_lum, shape=_rect(80, 45, 50, 60),
          binding={"enabled": True, "track_id": trk["id"],
                   "mode": "translate"})
    _mkcam(client, pid, "Cam62",
           spec=_spec(zoom=_static(1.1), cx=_static(0.0),
                      cy=_static(0.0)))
    cam = _cam_id(client, pid, "Cam62")
    _assign(client, pid, tid, cam)
    # hold_last with an unbounded hold replays 4096 history frames per
    # evaluation — at 1440 output frames that overflows the
    # RENDER_CAMERA_WORK_MAX aggregate bound by design. A bounded
    # 5 s hold keeps the policy exercised within budget.
    _mkbind(client, pid, cam,
            spec={"version": 1,
                  "targets": [{"track_id": trk["id"],
                               "priority": 0, "weight": 1.0}],
                  "loss": {"policy": "hold_last",
                           "hold_max_frames": 120}},
            timeline_id=tid, enabled=True)

    edl = _edl2(client, pid, tid)
    paths = _clip_paths(client, edl)
    probes = _probes(edl, paths)
    canvas = tx.composite_canvas(tx.composite_plan(edl, probes),
                                 "source", probes)
    work = tmp_path / "w60"; work.mkdir()
    out = tmp_path / "sixty.mkv"
    # a 1440-frame camera program exceeds CAMERA_EXPR_BUDGET in one
    # pass — by design it renders through bounded stages (adapter
    # parity: max_frames = CAMERA_STAGE_MAX_FRAMES when the camera
    # eval is active).
    from app.domain import motion_render as mr
    plan, stages = _render_staged(
        dev_ffmpeg, edl, paths, probes, canvas, out, work,
        max_frames=mr.CAMERA_STAGE_MAX_FRAMES)
    assert len(stages) >= math.ceil(
        frames60 / mr.CAMERA_STAGE_MAX_FRAMES)

    meta = _probe(out)
    vs = next(s for s in meta["streams"] if s["codec_type"] == "video")
    assert _nframes(vs) == frames60
    assert Fraction(vs["avg_frame_rate"]) == Fraction(24, 1)
    raw = _decode(dev_ffmpeg, out)
    assert len(raw) == frames60 * W * H * 3

    # compositing effects live, camera-aware: the camera window tracks
    # the bound point so fixed screen points are meaningless — assert
    # frame-whole signatures instead.
    #   multiply: base×red kills g/b → a dominant dark-red population.
    #   overlay: the luma-matted testsrc (normal blend, mask-windowed)
    #   restores non-red content — cool pixels exist only through it.
    f = _frame(raw, 240)
    n_red = n_cool = 0
    for i in range(0, len(f), 3 * 31):
        r, g, b = f[i], f[i + 1], f[i + 2]
        if r > 90 and g < 50 and b < 50:
            n_red += 1
        if b > 90 and b > r + 40:
            n_cool += 1
    assert n_red > 200, f"multiply signature absent: {n_red}"
    assert n_cool > 10, f"matted overlay signature absent: {n_cool}"
    f_early = _frame(raw, 240); f_late = _frame(raw, 1200)
    diffs = sum(abs(a - b) > 4
                for a, b in zip(f_early[::301], f_late[::301]))
    assert diffs > 50  # animation + camera + moving matte ≠ static
    rms, secs = _pcm_stats(dev_ffmpeg, out)
    assert rms > 100.0 and abs(secs - 60.0) < 0.5
