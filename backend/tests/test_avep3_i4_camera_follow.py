"""AVEP-3-I4 — canonical camera-follow engine tests.

Covers the authorized I4 packages: the versioned camerafollow/v1
contract + independent conformance fixtures (A), known-authored-target
resolution through the unchanged animation/spatial authorities (B),
follow modes + deterministic temporal smoothing + dead-zone + lead/lag
(C/D), multi-target + path-constrained framing (E), governed UCC (H),
additive persistence + lifecycle + backup v13 (H), and the honest
rendering/export refusal surfaces (I).

Every expected number is derived independently — the reference
generator tests/fixtures/gen_follow_vectors.py restates the contract
as hand-rolled math, never by invoking the implementation under test.
"""
import asyncio
import json
import math
import zipfile
from fractions import Fraction
from pathlib import Path

import pytest

from app.domain import anim_render as ar
from app.domain import camera_follow as F
from app.domain import camera_follow_store as CFS
from app.domain import spatial as S
from tests.conftest import make_project, wait_for_job
from tests.test_avep1_i2_animation import _set_anim
from tests.test_avep1_i3_animation_commands import _clip
from tests.test_avep3_i1_spatial import _mkpath, _path_id
from tests.test_avep3_i3_camera import (_assign, _cam_id, _camera,
                                      _cameras, _mkcam)
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _detail, _insert, _tl, _video

TOL = 1e-6
COMP = (1920.0, 1080.0)


# ── helpers ─────────────────────────────────────────────────────────

def _follows(client, pid):
    r = client.get(f"/api/projects/{pid}/camera-follows")
    assert r.status_code == 200, r.text
    return r.json()


def _follow(client, pid, fid):
    r = client.get(f"/api/projects/{pid}/camera-follows/{fid}")
    assert r.status_code == 200, r.text
    return r.json()


def _mkfollow(client, pid, camera_id, spec=None, expect=200, **kw):
    payload = {"camera_id": camera_id, **kw}
    if spec is not None:
        payload["spec"] = spec
    return _commit(client, pid, "camerafollow.create", payload,
                   expect=expect)


def _follow_id(client, pid):
    return _follows(client, pid)[0]["id"]


def _ops(client, pid, fid, ops, expect=200, **kw):
    return _commit(client, pid, "camerafollow.ops",
                   {"follow_id": fid, "operations": ops, **kw},
                   expect=expect)


def _target_spec(clip_id, **frag):
    spec = {"version": 1,
            "targets": [{"kind": "clip", "clip_id": clip_id,
                         "weight": 1.0, "anchor": "center"}]}
    for k, v in frag.items():
        if isinstance(v, dict) and isinstance(spec.get(k), dict):
            spec[k].update(v)
        else:
            spec[k] = v
    return spec


def _authored0(_f):
    return {"cx": 0.0, "cy": 0.0, "zoom": 1.0, "rotation_deg": 0.0,
            "anchor_x": 0.0, "anchor_y": 0.0}


def _linear_resolver(x0, y0, vx, vy, hw=None, hh=None):
    def resolve(_cid, f):
        x, y = x0 + vx * f, y0 + vy * f
        b = (x - hw, y - hh, x + hw, y + hh) \
            if hw is not None else None
        return {"available": True, "reason": None, "x": x, "y": y,
                "bounds": b}
    return resolve


def _anim_pos(client, clip_id, x0=0.0, x1=240.0, frames=72):
    """Clip with a clip_local pos_x ramp (0→x1 over `frames`f)."""
    _set_anim(client, clip_id, {"channels": [
        {"id": "ch-px", "param": "pos_x", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "keys": [{"id": "k0", "frame": 0, "value": x0,
                   "interp": "linear"},
                  {"id": "k1", "frame": frames, "value": x1,
                   "interp": "linear"}]},
        {"id": "ch-py", "param": "pos_y", "time_domain": "clip_local",
         "enabled": True, "origin_tl_frames": 0,
         "static_value": 0.0, "keys": []}]})


# ── shared conformance vectors ──────────────────────────────────────

VECTORS = json.loads(
    (Path(__file__).parent / "data"
     / "follow_conformance_vectors.json").read_text())


def _traj(tr, f):
    k = tr["kind"]
    if k == "linear":
        x, y = tr["x0"] + tr["vx"] * f, tr["y0"] + tr["vy"] * f
    elif k == "step":
        on = f >= tr["at"]
        x, y = (tr["x1"], tr["y1"]) if on else (tr["x0"], tr["y0"])
    elif k == "gap":
        if tr["a0"] <= f < tr["a1"]:
            return {"x": None, "y": None, "bounds": None,
                    "available": False, "reason": "out_of_range"}
        x = tr["x0"] + tr.get("vx", 0.0) * f
        y = tr["y0"] + tr.get("vy", 0.0) * f
    else:
        x, y = tr["x"], tr["y"]
    hw, hh = tr.get("hw"), tr.get("hh")
    return {"x": x, "y": y,
            "bounds": (x - hw, y - hh, x + hw, y + hh)
            if hw is not None else None,
            "available": True, "reason": None}


def _line_path_doc(seg):
    return S.parse_path_geometry(
        {"version": 1, "closed": False,
         "nodes": [{"id": "a", "x": seg[0][0], "y": seg[0][1]},
                   {"id": "b", "x": seg[1][0], "y": seg[1][1]}],
         "segments": [{"id": "s", "kind": "linear"}]})


_MAX_ERR: dict[str, float] = {}


def test_shared_conformance_vectors():
    """All vector cases — expected values from the independent
    reference generator, never the implementation. The TS mirror
    asserts the same file (followEval.test.ts)."""
    tol = VECTORS["declared_tolerances"]
    for case in VECTORS["cases"]:
        spec = dict(case["spec"])
        seg = spec.get("path", {}).pop("seg", None)
        spec["targets"] = [
            {"kind": "clip", "clip_id": t["clip_id"],
             "weight": t["weight"], "anchor": t["anchor"]}
            for t in case["targets"]]
        spec = F.validate_spec(spec)
        trajs = {t["clip_id"]: t["traj"] for t in case["targets"]}
        path_doc = _line_path_doc(seg) if seg else None
        out = F.eval_follow(
            spec, case["frame"],
            resolve_target=lambda cid, f: _traj(trajs[cid], f),
            eval_authored=lambda f: case["authored"],
            comp_w=case["comp"][0], comp_h=case["comp"][1],
            fps=case["fps"], path_doc=path_doc)
        e = case["expected"]
        assert out["status"] == e["status"], (
            f"{case['name']}: {out['status']} != {e['status']}")
        if e["status"] != "resolved":
            continue
        lim = tol["proj_abs"] if seg else tol["param_abs"]
        for p, v in e["params"].items():
            err = abs(out["params"][p] - v)
            assert err <= lim, (case["name"], p,
                                out["params"][p], v)
            _MAX_ERR[case["name"]] = max(
                _MAX_ERR.get(case["name"], 0.0), err)
    for _k, _e in _MAX_ERR.items():
        print(f"maxerr[{_k}] = {_e:.3e}")


# ── A: schema validation ────────────────────────────────────────────

def test_spec_validation_rejects_malformed():
    for bad in (None, [], "x", {"version": 0}, {"version": 2},
                {"version": 1, "bogus": 1},
                {"version": 1, "mode": "teleport"},
                {"version": 1, "axes": "z"},
                {"version": 1, "fallback": "guess"},
                {"version": 1, "anchor": {"u": 2.0}},
                {"version": 1, "anchor": {"v": -0.5}},
                {"version": 1, "offset": {"x": 2e6}},
                {"version": 1, "dead_zone": {"w": 1.5}},
                {"version": 1, "smoothing": {"tau_seconds": -1.0}},
                {"version": 1, "temporal": {"lead_frames": 1.5}},
                {"version": 1, "temporal": {"lead_frames": True}},
                {"version": 1, "targets": {}},
                {"version": 1, "targets": [{"clip_id": ""}]},
                {"version": 1, "targets": [{"clip_id": "c",
                                            "weight": 0.0}]},
                {"version": 1,
                 "targets": [{"clip_id": "c"}, {"clip_id": "c"}]},
                {"version": 1, "override": {"zoom_scale": 0.0}},
                {"version": 1,
                 "framing": {"min_zoom": 4.0, "max_zoom": 2.0}},
                {"version": 1, "path": {"mode": "project",
                                        "offset_x": 5.0}}):
        with pytest.raises(F.FollowError):
            F.validate_spec(bad)


def test_spec_mode_coherence():
    """Named modes are canonical parameter families — contradictory
    compositions refuse (declare 'custom' instead)."""
    tgt = {"targets": [{"clip_id": "c"}]}
    for bad in ({"mode": "locked", "smoothing": {"tau_seconds": 0.5}},
                {"mode": "locked", "temporal": {"lead_frames": 2}},
                {"mode": "locked", "dead_zone": {"w": 0.5}},
                {"mode": "smooth"},
                {"mode": "smooth", "smoothing": {"tau_seconds": 0.5},
                 "dead_zone": {"w": 0.4}},
                {"mode": "lead", "temporal": {"lag_frames": 2}},
                {"mode": "lead"},
                {"mode": "lag"},
                {"mode": "dead_zone"},
                {"mode": "dead_zone", "dead_zone": {"w": 0.0,
                                                   "h": 0.0}}):
        with pytest.raises(F.FollowError):
            F.validate_spec({"version": 1, **tgt, **bad})
    # custom accepts arbitrary composition
    v = F.validate_spec({"version": 1, "mode": "custom", **tgt,
                         "smoothing": {"tau_seconds": 0.4},
                         "dead_zone": {"w": 0.3}})
    assert v["mode"] == "custom"


def test_target_bound():
    with pytest.raises(F.FollowError):
        F.validate_spec({"version": 1, "targets": [
            {"clip_id": f"c{i}"} for i in range(65)]})
    v = F.validate_spec({"version": 1, "targets": [
        {"clip_id": f"c{i}"} for i in range(64)]})
    assert len(v["targets"]) == 64


# ── B–E: evaluation semantics (independent math asserts) ────────────

def _spec(**frag):
    return F.validate_spec({"version": 1, **frag})


def test_locked_maps_target_to_look_at():
    """Locked: screen(T) lands on the framing anchor — cx = T.x−W/2
    with a centered anchor (independent closed form)."""
    spec = _spec(mode="locked",
                 targets=[{"clip_id": "c", "weight": 1.0}])
    res = _linear_resolver(960.0, 540.0, 10.0, 2.0)
    out = F.eval_follow(spec, 30, resolve_target=res,
                        eval_authored=_authored0, comp_w=1920,
                        comp_h=1080, fps=30.0)
    # T(30) = (1260, 600) → cx = 300, cy = 60
    assert out["status"] == "resolved"
    assert out["params"]["cx"] == pytest.approx(300.0)
    assert out["params"]["cy"] == pytest.approx(60.0)


def test_rule_of_thirds_anchor():
    """u=1/3 framing anchor: D = T − a + R(a − Δa/z) — with identity
    authored camera the look-at is T − Δa."""
    spec = _spec(mode="locked",
                 anchor={"u": 1.0 / 3.0, "v": 0.5},
                 targets=[{"clip_id": "c", "weight": 1.0}])
    res = _linear_resolver(800.0, 540.0, 0.0, 0.0)
    out = F.eval_follow(spec, 0, resolve_target=res,
                        eval_authored=_authored0, comp_w=1920,
                        comp_h=1080, fps=30.0)
    # Δa = ((1/3−½)·1920, 0) = (−320, 0) → look_at = 800 − (−320)=1120
    assert out["look_at"] == pytest.approx([1120.0, 540.0])
    assert out["params"]["cx"] == pytest.approx(1120.0 - 960.0)


def test_ema_lags_moving_target():
    """EMA trails the raw desired position on a moving target; the
    lag equals (1−α)/α·v·dt in steady state (independent)."""
    tau, fps = 0.25, 30.0
    spec = _spec(mode="smooth", smoothing={"tau_seconds": tau},
                 targets=[{"clip_id": "c", "weight": 1.0}])
    res = _linear_resolver(0.0, 540.0, 10.0, 0.0)
    out = F.eval_follow(spec, 300, resolve_target=res,
                        eval_authored=_authored0, comp_w=1920,
                        comp_h=1080, fps=fps)
    alpha = 1.0 - math.exp(-1.0 / (tau * fps))
    # steady-state EMA of a ramp lags by (1−α)/α frames of motion
    lag_px = (1.0 - alpha) / alpha * 10.0
    assert out["look_at"][0] == pytest.approx(3000.0 - lag_px,
                                              abs=1e-4)


def test_dead_zone_holds_then_slides():
    """Inside the zone: zero motion; on exit the camera slides by the
    overshoot only — the target rests ON the zone boundary, then the
    zone latches again (deterministic seeded reconstruction)."""
    spec = _spec(mode="dead_zone", dead_zone={"w": 0.5, "h": 0.5},
                 targets=[{"clip_id": "c", "weight": 1.0}])
    # step: target dwells at 300 until f=30, then 1200 — independent:
    # zone half-width 480; seed cur=300 → at the jump d=1200 exits,
    # slide cur = 1200 − 480 = 720 → cx = 720 − 960 = −240, holds.
    def res(_cid, f):
        x = 1200.0 if f >= 30 else 300.0
        return {"available": True, "reason": None, "x": x,
                "y": 540.0, "bounds": None}
    o0 = F.eval_follow(spec, 29, resolve_target=res,
                       eval_authored=_authored0, comp_w=1920,
                       comp_h=1080, fps=30.0)
    assert o0["params"]["cx"] == pytest.approx(300.0 - 960.0)
    for f in (30, 31, 50, 150):
        o1 = F.eval_follow(spec, f, resolve_target=res,
                           eval_authored=_authored0, comp_w=1920,
                           comp_h=1080, fps=30.0)
        assert o1["params"]["cx"] == pytest.approx(-240.0)


def test_determinism_any_order():
    """Sequential / seek / reverse / random / repeated — identical
    results (pure bounded reconstruction)."""
    spec = _spec(mode="smooth", smoothing={"tau_seconds": 0.3},
                 targets=[{"clip_id": "c", "weight": 1.0}])
    res = _linear_resolver(100.0, 200.0, 7.0, 3.0)

    def ev(f):
        return F.eval_follow(spec, f, resolve_target=res,
                             eval_authored=_authored0, comp_w=1920,
                             comp_h=1080, fps=30.0)

    seq = [ev(f)["params"]["cx"] for f in range(0, 121, 10)]
    import random
    order = list(range(0, 121, 10))
    random.Random(7).shuffle(order)
    shuffled = {f: ev(f)["params"]["cx"] for f in order}
    rev = {f: ev(f)["params"]["cx"]
           for f in reversed(range(0, 121, 10))}
    for i, f in enumerate(range(0, 121, 10)):
        assert shuffled[f] == seq[i] == rev[f]
        assert ev(f) == ev(f)                     # repeated


def test_eval_window_bounded():
    """Work bound is finite + disclosed: a long-history follow never
    replays an arbitrary timeline; truncation is honest."""
    spec = _spec(mode="smooth", smoothing={"tau_seconds": 600.0},
                 targets=[{"clip_id": "c", "weight": 1.0},
                          {"clip_id": "d", "weight": 1.0}])
    res = _linear_resolver(0.0, 0.0, 1.0, 0.0)
    out = F.eval_follow(spec, 100000, resolve_target=res,
                        eval_authored=_authored0, comp_w=1920,
                        comp_h=1080, fps=30.0)
    d = out["diagnostics"]
    assert d["window"] <= F.HISTORY_MAX_FRAMES
    assert d["work"] <= F.FOLLOW_EVAL_LIMIT + 3 * (
        F.HISTORY_MAX_FRAMES)
    # 2 targets → per-frame cost 3 → the 8192 aggregate truncates the
    # 4096-frame window to 2730 — disclosed, never unbounded.
    assert d["truncated"] is True
    assert d["window"] == F.FOLLOW_EVAL_LIMIT // 3


def test_unavailable_target_semantics():
    """hold → last-seen in-window position; refuse → status refused;
    never a silent retarget."""
    spec = _spec(mode="locked", fallback="hold",
                 targets=[{"clip_id": "c", "weight": 1.0}])

    def gap_res(_cid, f):
        if 40 <= f < 60:
            return {"available": False, "reason": "out_of_range",
                    "x": None, "y": None, "bounds": None}
        return {"available": True, "reason": None,
                "x": 960.0 + 10.0 * f, "y": 540.0, "bounds": None}
    out = F.eval_follow(spec, 50, resolve_target=gap_res,
                        eval_authored=_authored0, comp_w=1920,
                        comp_h=1080, fps=30.0)
    # last resolved inside the window: f=39 → x=1350 → cx=390
    assert out["status"] == "resolved"
    assert out["params"]["cx"] == pytest.approx(390.0)
    spec2 = _spec(mode="locked", fallback="refuse",
                  targets=[{"clip_id": "c", "weight": 1.0}])
    out2 = F.eval_follow(spec2, 50, resolve_target=gap_res,
                         eval_authored=_authored0, comp_w=1920,
                         comp_h=1080, fps=30.0)
    assert out2["status"] == "refused"
    # never-resolved under hold → authored passthrough
    def none_res(_cid, f):
        return {"available": False, "reason": "missing_or_foreign",
                "x": None, "y": None, "bounds": None}
    out3 = F.eval_follow(spec, 5, resolve_target=none_res,
                         eval_authored=_authored0, comp_w=1920,
                         comp_h=1080, fps=30.0)
    assert out3["status"] == "unavailable"


def test_multi_target_weighted_centroid():
    spec = _spec(mode="locked",
                 targets=[{"clip_id": "a", "weight": 1.0},
                          {"clip_id": "b", "weight": 3.0}])

    def res(cid, _f):
        p = {"a": (300.0, 300.0), "b": (1500.0, 900.0)}[cid]
        return {"available": True, "reason": None, "x": p[0],
                "y": p[1], "bounds": None}
    out = F.eval_follow(spec, 0, resolve_target=res,
                        eval_authored=_authored0, comp_w=1920,
                        comp_h=1080, fps=30.0)
    # centroid = (300+3·1500)/4 = 1200, (300+3·900)/4 = 750
    assert out["look_at"] == pytest.approx([1200.0, 750.0])


def test_adaptive_zoom_point_only_disclosed():
    """No authoritative bounds → adaptive zoom inert AND disclosed —
    never a silent containment claim."""
    spec = _spec(mode="locked",
                 framing={"adaptive_zoom": True, "margin": 10.0},
                 targets=[{"clip_id": "c", "weight": 1.0}])
    res = _linear_resolver(960.0, 540.0, 0.0, 0.0)
    out = F.eval_follow(spec, 0, resolve_target=res,
                        eval_authored=_authored0, comp_w=1920,
                        comp_h=1080, fps=30.0)
    assert out["zoom"] is None
    assert any("point-only" in n
               for n in out["diagnostics"]["notes"])


# ── target resolution through real timeline state ───────────────────

def _clip_follow_state(client, pid, tid, cid):
    c = next(c for c in _detail(client, pid, tid)["clips"]
             if c["id"] == cid)
    return (c.get("camera") or {}).get("follow")


def test_resolve_clip_target_end_to_end(client):
    """Authored pos_x animation resolves the comp-space anchor — the
    follow-eval endpoint composes the canonical result over the real
    API."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    _insert(client, pid, t["id"], _video(client, pid, "t.mp4",
                                         sha="f" * 64))
    cid = _detail(client, pid, t["id"])["clips"][0]["id"]
    _anim_pos(client, cid, x0=0.0, x1=240.0)
    _mkcam(client, pid, "FC")
    cam = _cam_id(client, pid, "FC")
    _assign(client, pid, t["id"], cam)
    _mkfollow(client, pid, cam, spec=_target_spec(cid, mode="locked"),
              enabled=True)
    r = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                   "/follow-eval?frame=36")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["follow"]["enabled"] is True
    ev = d["evaluated"]
    assert ev["status"] == "resolved"
    # independent: probe 832×480 fits to 1872×1080 (scale 2.25) →
    # bx=(1920−1872)/2=24; anchor defaults to the rect CENTER →
    # pos = 24 + 936 + pos_x(36) = 24 + 936 + 120 = 1080
    tgt = ev["targets"][0]
    assert tgt["available"] is True
    assert tgt["x"] == pytest.approx(1080.0, abs=1.5)
    # bounds carry the transformed fitted rect (x0=bx, x1=bx+1872)
    assert tgt["bounds"][0] == pytest.approx(144.0, abs=1.5)
    assert tgt["bounds"][2] == pytest.approx(2016.0, abs=1.5)
    # out-of-range frame → deterministic unavailable
    d2 = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                    "/follow-eval?frame=99999").json()
    assert d2["evaluated"] is None or \
        d2["evaluated"]["status"] in ("unavailable", "refused")
    # disabled follow → evaluated stays null (inert)
    fid = _follow_id(client, pid)
    _commit(client, pid, "camerafollow.update",
            {"follow_id": fid, "enabled": False})
    d3 = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                    "/follow-eval?frame=36").json()
    assert d3["follow"]["enabled"] is False
    assert d3["evaluated"] is None


def test_clip_serialization_carries_follow(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"], sha="e" * 64, name="s.mp4")
    _mkcam(client, pid, "S")
    cam = _cam_id(client, pid, "S")
    _assign(client, pid, t["id"], cam)
    _mkfollow(client, pid, cam, spec=_target_spec(cid))
    st = _clip_follow_state(client, pid, t["id"], cid)
    assert st["enabled"] is False          # created disabled
    assert st["spec"]["mode"] == "locked"
    assert st["spec"]["targets"][0]["clip_id"] == cid
    # the timeline-fallback camera covers every clip on the timeline
    cid2 = _clip(client, pid, t["id"], sha="e1" * 31, name="s2.mp4")
    assert _clip_follow_state(client, pid, t["id"], cid2)[
        "id"] == st["id"]
    # a timeline with no camera assignment → no follow
    t2 = _tl(client, pid, "Cut 2")
    cid3 = _clip(client, pid, t2["id"], sha="e2" * 31, name="s3.mp4")
    assert _clip_follow_state(client, pid, t2["id"], cid3) is None


def test_target_clip_deleted_resolves_unavailable(client):
    """Deleting a target clip → deterministic unavailability at eval,
    never a crash, never a silent retarget."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"], sha="dd" * 32, name="d.mp4")
    _mkcam(client, pid, "D")
    cam = _cam_id(client, pid, "D")
    _assign(client, pid, t["id"], cam)
    _mkfollow(client, pid, cam, spec=_target_spec(cid), enabled=True)
    _commit(client, pid, "timeline.clip.remove",
            {"timeline_id": t["id"], "clip_id": cid})
    d = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                   "/follow-eval?frame=10").json()
    assert d["evaluated"]["status"] in ("unavailable", "refused")


# ── H: governed UCC ─────────────────────────────────────────────────

def test_preview_does_not_mutate(client):
    pid = make_project(client)["id"]
    _mkcam(client, pid, "PV")
    cam = _cam_id(client, pid, "PV")
    p = _preview(client, pid, "camerafollow.create",
                 {"camera_id": cam})
    assert p["command"]["command_type"] == "camerafollow.create"
    assert _follows(client, pid) == []
    _mkfollow(client, pid, cam)
    fid = _follow_id(client, pid)
    p = _preview(client, pid, "camerafollow.update",
                 {"follow_id": fid, "enabled": True})
    assert p["resolved_camerafollow"]["enabled"] is False
    assert _follow(client, pid, fid)["enabled"] is False


def test_follow_crud_and_ops(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"], sha="ab" * 32, name="o.mp4")
    _mkcam(client, pid, "O")
    cam = _cam_id(client, pid, "O")
    _mkfollow(client, pid, cam)
    fid = _follow_id(client, pid)
    st = _follow(client, pid, fid)
    assert st["contract"] == "camerafollow/v1"
    assert st["enabled"] is False            # created disabled
    assert st["spec"]["targets"] == []
    # second follow on the same camera refuses
    _mkfollow(client, pid, cam, expect=422)
    # staged ops: target + mode + smooth + anchor + axes
    _ops(client, pid, fid, [
        {"op": "fol.target.add", "clip_id": cid, "weight": 2.0},
        {"op": "fol.mode", "mode": "smooth"},
        {"op": "fol.smooth", "tau_seconds": 0.4},
        {"op": "fol.anchor", "u": 1.0 / 3.0, "v": 0.5},
        {"op": "fol.axes", "axes": "x"},
        {"op": "fol.enable", "enabled": True}])
    st = _follow(client, pid, fid)
    assert st["enabled"] is True
    sp = st["spec"]
    assert sp["mode"] == "smooth" and sp["axes"] == "x"
    assert sp["smoothing"]["tau_seconds"] == pytest.approx(0.4)
    assert sp["anchor"]["u"] == pytest.approx(1.0 / 3.0)
    assert sp["targets"] == [{"kind": "clip", "clip_id": cid,
                              "weight": 2.0, "anchor": "center"}]
    # incoherent op batch refuses whole (mode 'smooth' + deadzone)
    r = _ops(client, pid, fid,
             [{"op": "fol.deadzone", "w": 0.5, "h": 0.5}], expect=422)
    assert "dead" in r.text or "smooth" in r.text
    assert _follow(client, pid, fid)["spec"]["dead_zone"]["w"] == 0.0
    # weight + anchor + remove + reset
    _ops(client, pid, fid, [
        {"op": "fol.target.weight", "clip_id": cid, "weight": 5.0},
        {"op": "fol.target.anchor", "clip_id": cid, "anchor": "left"}])
    sp = _follow(client, pid, fid)["spec"]["targets"][0]
    assert sp["weight"] == 5.0 and sp["anchor"] == "left"
    _ops(client, pid, fid, [{"op": "fol.target.remove",
                             "clip_id": cid}])
    assert _follow(client, pid, fid)["spec"]["targets"] == []
    _ops(client, pid, fid, [{"op": "fol.reset"}])
    st = _follow(client, pid, fid)
    assert st["spec"]["mode"] == "locked"
    # delete
    _commit(client, pid, "camerafollow.delete", {"follow_id": fid})
    assert _follows(client, pid) == []


def test_revision_pin_stale_refusal(client):
    pid = make_project(client)["id"]
    _mkcam(client, pid, "R")
    cam = _cam_id(client, pid, "R")
    _mkfollow(client, pid, cam)
    fid = _follow_id(client, pid)
    _commit(client, pid, "camerafollow.update",
            {"follow_id": fid, "enabled": True})
    r = _commit(client, pid, "camerafollow.update",
                {"follow_id": fid, "enabled": False,
                 "expected_follow_revision": 1}, expect=422)
    assert "revision conflict" in r.text
    _commit(client, pid, "camerafollow.update",
            {"follow_id": fid, "enabled": False,
             "expected_follow_revision": 2})
    assert _follow(client, pid, fid)["revision"] == 3


def test_ownership_and_envelope_refusals(client):
    pid = make_project(client)["id"]
    other = make_project(client, "Other")["id"]
    _mkcam(client, pid, "Mine")
    cam = _cam_id(client, pid, "Mine")
    # cross-project camera → 404
    r = _commit(client, other, "camerafollow.create",
                {"camera_id": cam}, expect=404)
    assert "not found in this project" in r.text
    _mkfollow(client, pid, cam)
    fid = _follow_id(client, pid)
    # cross-project follow → 404
    _commit(client, other, "camerafollow.update",
            {"follow_id": fid, "enabled": True}, expect=404)
    # unknown payload fields → 422
    _commit(client, pid, "camerafollow.update",
            {"follow_id": fid, "surprise": 1}, expect=422)
    _commit(client, pid, "camerafollow.create",
            {"camera_id": cam, "oops": 1}, expect=422)
    # unknown follow → 404
    _commit(client, pid, "camerafollow.update",
            {"follow_id": "nope", "enabled": True}, expect=404)
    # malformed spec on create → 422
    _mkcam(client, pid, "M2")
    cam2 = _cam_id(client, pid, "M2")
    _mkfollow(client, pid, cam2,
              spec={"version": 1, "mode": "bogus"}, expect=422)
    # foreign target clip → 422
    cid_other = _clip(client, other, _tl(client, other)["id"],
                      sha="cc" * 32, name="x.mp4")
    _mkfollow(client, pid, cam2,
              spec=_target_spec(cid_other), expect=422)


def test_camera_delete_restrict_with_follow(client):
    """A followed camera refuses deletion until the follow is
    deleted first (RESTRICT made graceful — never silent drop)."""
    pid = make_project(client)["id"]
    _mkcam(client, pid, "Del")
    cam = _cam_id(client, pid, "Del")
    _mkfollow(client, pid, cam)
    fid = _follow_id(client, pid)
    r = _commit(client, pid, "camera.delete", {"camera_id": cam},
                expect=422)
    assert "follow" in r.text.lower()
    _commit(client, pid, "camerafollow.delete", {"follow_id": fid})
    _commit(client, pid, "camera.delete", {"camera_id": cam})
    assert _cameras(client, pid) == []


def test_follow_duplicate_command(client):
    pid = make_project(client)["id"]
    _mkcam(client, pid, "A")
    _mkcam(client, pid, "B")
    ca, cb = _cam_id(client, pid, "A"), _cam_id(client, pid, "B")
    _mkfollow(client, pid, ca, spec={"version": 1, "mode": "custom",
                                     "offset": {"x": 12.0}},
              enabled=True)
    fid = _follow_id(client, pid)
    _commit(client, pid, "camerafollow.duplicate",
            {"follow_id": fid, "camera_id": cb})
    fs = _follows(client, pid)
    assert len(fs) == 2
    dup = next(f for f in fs if f["camera_id"] == cb)
    assert dup["id"] != fid and dup["enabled"] is True
    assert dup["spec"]["offset"]["x"] == 12.0


# ── H: persistence — duplication + backup ───────────────────────────

def test_project_duplicate_remaps_follows(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"], sha="bf" * 32, name="dup.mp4")
    _mkpath(client, pid, name="P", geo={
        "version": 1, "closed": False,
        "nodes": [{"id": "a", "x": 0.0, "y": 400.0},
                  {"id": "b", "x": 1920.0, "y": 400.0}],
        "segments": [{"id": "s", "kind": "linear"}]})
    path_id = _path_id(client, pid, "P")
    _mkcam(client, pid, "Dup")
    cam = _cam_id(client, pid, "Dup")
    _mkfollow(client, pid, cam, spec={
        "version": 1, "mode": "custom",
        "targets": [{"kind": "clip", "clip_id": cid}],
        "path": {"path_id": path_id, "mode": "offset",
                 "offset_y": -30.0}})
    _commit(client, pid, "project.duplicate", {"name": "Copy"})
    pid2 = next(p["id"] for p in client.get("/api/projects").json()
                if p.get("name") == "Copy" and p["id"] != pid)
    fs2 = _follows(client, pid2)
    assert len(fs2) == 1
    f2 = fs2[0]
    assert f2["id"] != _follow_id(client, pid)
    cams2 = _cameras(client, pid2)
    assert f2["camera_id"] == cams2[0]["id"]   # bound to copied cam
    assert f2["spec"]["targets"][0]["clip_id"] != cid  # remapped
    assert f2["spec"]["path"]["path_id"] != path_id    # remapped
    tls2 = client.get(f"/api/projects/{pid2}/timelines").json()
    clips2 = _detail(client, pid2, tls2[0]["id"])["clips"]
    assert f2["spec"]["targets"][0]["clip_id"] == clips2[0]["id"]


def test_timeline_duplicate_deterministic_unavailable(client):
    """The follow binds its camera, not a timeline — after timeline
    duplication its targets belong to the SOURCE timeline and resolve
    deterministically unavailable on the copy (no silent retarget,
    no dangling)."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"], sha="b1" * 32, name="td.mp4")
    _mkcam(client, pid, "TD")
    cam = _cam_id(client, pid, "TD")
    _assign(client, pid, t["id"], cam)
    _mkfollow(client, pid, cam, spec=_target_spec(cid), enabled=True)
    _commit(client, pid, "timeline.duplicate",
            {"timeline_id": t["id"], "name": "T2"})
    tls = client.get(f"/api/projects/{pid}/timelines").json()
    t2 = next(x for x in tls if x["name"] == "T2")
    d = client.get(f"/api/projects/{pid}/timelines/{t2['id']}"
                   "/follow-eval?frame=10").json()
    assert d["evaluated"] is None or \
        d["evaluated"]["status"] in ("unavailable", "refused")
    # the source timeline still resolves
    d0 = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                    "/follow-eval?frame=10").json()
    assert d0["evaluated"]["status"] == "resolved"


def test_backup_v13_roundtrip(client, tmp_path):
    """Follows ride the v13 package; clip/path refs remap to the
    restored identities."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    import hashlib
    payload = b"v" * 100
    sha = hashlib.sha256(payload).hexdigest()
    blob = tmp_path / "data" / "blobs" / sha[:2] / "v"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(payload)
    cid = _clip(client, pid, t["id"], sha=sha, name="bk.mp4")
    _mkpath(client, pid, name="BP", geo={
        "version": 1, "closed": False,
        "nodes": [{"id": "a", "x": 0.0, "y": 400.0},
                  {"id": "b", "x": 1920.0, "y": 400.0}],
        "segments": [{"id": "s", "kind": "linear"}]})
    path_id = _path_id(client, pid, "BP")
    _mkcam(client, pid, "BC")
    cam = _cam_id(client, pid, "BC")
    _mkfollow(client, pid, cam, spec={
        "version": 1, "mode": "smooth",
        "smoothing": {"tau_seconds": 0.35},
        "targets": [{"kind": "clip", "clip_id": cid, "weight": 2.0}],
        "path": {"path_id": path_id, "mode": "offset",
                 "offset_y": -30.0}}, enabled=True)

    _commit(client, pid, "backup.export", {"kind": "backup"})
    job = client.get(f"/api/projects/{pid}/jobs").json()[-1]
    done = wait_for_job(client, pid, job["id"], timeout=120)
    assert done["status"] == "succeeded", done.get("error") or done
    pkg = Path(done["result_json"]["package_path"])
    with zipfile.ZipFile(pkg) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["format_version"] == 15
    assert len(manifest["entities"]["camera_follows"]) == 1

    r = client.post("/api/packages/import",
                    json={"package_path": str(pkg)})
    assert r.status_code == 200, r.text
    done = wait_for_job(client, r.json()["project_id"],
                        r.json()["job_id"], timeout=120)
    assert done["status"] == "succeeded", done.get("error") or done
    pid2 = r.json()["project_id"]
    fs2 = _follows(client, pid2)
    assert len(fs2) == 1 and fs2[0]["enabled"] is True
    sp = fs2[0]["spec"]
    assert sp["mode"] == "smooth"
    assert sp["smoothing"]["tau_seconds"] == pytest.approx(0.35)
    assert sp["targets"][0]["clip_id"] != cid       # remapped
    assert sp["path"]["path_id"] != path_id          # remapped
    tls2 = client.get(f"/api/projects/{pid2}/timelines").json()
    clips2 = _detail(client, pid2, tls2[0]["id"])["clips"]
    assert sp["targets"][0]["clip_id"] == clips2[0]["id"]


def test_legacy_project_neutral(client):
    """No follow data → the follow block is absent/null everywhere —
    exact legacy camera behavior preserved."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"], sha="b2" * 32, name="lg.mp4")
    assert _clip_follow_state(client, pid, t["id"], cid) is None
    assert _follows(client, pid) == []
    d = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                   "/follow-eval?frame=5").json()
    assert d["follow"] is None and d["evaluated"] is None


def test_migration_0037_additive_idempotent(settings):
    """0037 creates camera_follows on any predecessor; re-upgrade on
    a stamped old head stays idempotent."""
    import sqlalchemy as sa
    from alembic import command as alembic_command
    from alembic.config import Config

    from app.db.session import create_engine_for
    from app.main import _alembic_script_location, run_migrations

    run_migrations(settings.db_url)
    engine = create_engine_for(settings.db_url)
    names = set(sa.inspect(engine).get_table_names())
    assert "camera_follows" in names
    cols = {c["name"] for c in sa.inspect(
        engine).get_columns("camera_follows")}
    assert {"id", "project_id", "camera_id", "contract", "enabled",
            "spec_json", "revision", "created_at",
            "updated_at"} <= cols
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE camera_follows")
    cfg = Config()
    cfg.set_main_option("script_location",
                        str(_alembic_script_location()))
    cfg.set_main_option("sqlalchemy.url", settings.db_url)
    alembic_command.stamp(cfg, "0036_i3")
    alembic_command.upgrade(cfg, "head")
    names = set(sa.inspect(engine).get_table_names())
    assert "camera_follows" in names


# ── I: honest refusal surfaces ──────────────────────────────────────

def test_check_clip_renderable_admits_enabled_follow():
    """I5 — an enabled follow is no longer a per-clip refusal: the
    composed evaluation is program-level
    (``motion_render.program_camera``). check_clip_renderable admits
    enabled/disabled/absent uniformly."""
    def clip(follow):
        return {"clip_id": "c1", "occ_end_frame": 72,
                "animation": {"channels": []},
                "camera": {"camera": {"enabled": False, "id": "cam"},
                           "follow": follow}}
    ar.check_clip_renderable(
        clip({"enabled": True, "id": "f1"}), Fraction(24, 1))
    for inert in ({"enabled": False, "id": "f1"}, None, {}):
        ar.check_clip_renderable(
            {"clip_id": "c1", "occ_end_frame": 72,
             "animation": {"channels": []},
             "camera": {"camera": {"enabled": False, "id": "cam"},
                        "follow": inert or None}},
            Fraction(24, 1))


def test_export_validate_admits_enabled_follow(client):
    """I5 — the adapter validate surface admits a committed enabled
    follow on the v2 document (the program-level admission evaluates
    it, honoring 'hold' → authored passthrough); the honest refusals
    are the v1-shaped-document guard and a 'refuse'-fallback spec
    whose target cannot resolve."""
    from app.adapters import timeline_export as te
    adapter = te.TimelineExportAdapter(None, None, None)
    cam = {"camera": {"id": "cam9", "enabled": True,
                      "spec": {"version": 1,
                               "channels": {"zoom":
                                            {"static_value": 1.0,
                                             "keys": [],
                                             "enabled": True}},
                               "path": None}},
            "follow": {"enabled": True, "id": "f9",
                       "spec": _spec(mode="locked", targets=[],
                                     fallback="hold")}}
    clip = {"clip_id": "c1", "track_id": "tr1",
            "start_frames": 0,
            "timeline_frames": {"num": 24, "den": 1},
            "in_frame": 0, "out_frame": 24, "sha256": "0" * 64,
            "source": {"fps_num": 24, "fps_den": 1,
                       "width": 640, "height": 360},
            "camera": cam}
    base = {"timebase": {"num": 24, "den": 1},
            "tracks": [{"id": "tr1", "kind": "video", "position": 0}],
            "clips": [clip], "camera_timeline": cam}
    req = {"profile": "source",
           "edl": dict(base, format="ade-edl/2")}
    errs = asyncio.run(adapter.validate(req))
    assert not any("follow" in e for e in errs), errs
    # 'refuse' fallback + no resolvable target → the plan-time
    # refusal surfaces at validate, honestly.
    refuse_cam = dict(cam, follow={
        "enabled": True, "id": "f10",
        "spec": _spec(mode="locked",
                      targets=[{"kind": "clip",
                                "clip_id": "absent",
                                "weight": 1.0}],
                      fallback="refuse")})
    req_r = {"profile": "source",
             "edl": dict(base, format="ade-edl/2",
                         clips=[dict(clip, camera=refuse_cam)])}
    errs_r = asyncio.run(adapter.validate(req_r))
    assert any("follow" in e for e in errs_r), errs_r
    # v1-shaped document + enabled state → refused closed.
    req1 = {"profile": "source",
            "edl": dict(base, format="ade-edl/1")}
    errs1 = asyncio.run(adapter.validate(req1))
    assert any("follow" in e for e in errs1)


# ── bounds ──────────────────────────────────────────────────────────

def test_spec_byte_bound():
    """The serialized-payload bound is enforced at the store layer —
    explicit and predictable, not an arbitrary product cap."""
    from app.domain.camera_follow_store import _spec_text
    big = {"version": 1,
           "targets": [{"kind": "clip", "clip_id": "x" * 80,
                        "weight": 1.0, "anchor": "center"}
                       for _ in range(300)]}
    with pytest.raises(CFS.FollowStoreError):
        _spec_text(big)
    # a maximal VALID spec still fits comfortably under the bound
    ok = _spec(mode="locked",
               targets=[{"clip_id": f"c{i}" + "x" * 70, "weight": 1.0}
                        for i in range(64)])
    _spec_text(ok)


def test_eval_work_bound_disclosed():
    """Aggregate evaluation bound truncates the window explicitly —
    never unbounded replay."""
    spec = _spec(mode="dead_zone", dead_zone={"w": 0.9, "h": 0.9},
                 targets=[{"clip_id": f"c{i}", "weight": 1.0}
                          for i in range(8)])

    def res(_cid, _f):
        return {"available": True, "reason": None, "x": 500.0,
                "y": 500.0, "bounds": None}
    out = F.eval_follow(spec, 10, resolve_target=res,
                        eval_authored=_authored0, comp_w=1920,
                        comp_h=1080, fps=30.0)
    d = out["diagnostics"]
    assert d["truncated"] is True
    assert d["work"] <= F.FOLLOW_EVAL_LIMIT + 9 * 10
