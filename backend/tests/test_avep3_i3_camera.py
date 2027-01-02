"""AVEP-3-I3 — canonical virtual camera engine tests.

Covers the authorized I3 packages: the versioned cameraspec/v1
contract and independent geometric fixtures (A), animation/spatial
reuse + shot-local time domain (B), multi-camera shot assignment and
deterministic active-camera resolution (C), governed UCC commands (G),
additive persistence + lifecycle + backup v12 (H), and the honest
rendering/export refusal surfaces (I).

Every expected number is derived independently — the same closed-form
algebra stated in the camera contract (screen(p) = C + z·R(−θ)·(p−P)
+ z·(P−L)), never by invoking the implementation under test.
"""
import asyncio
import json
import math
import zipfile
from fractions import Fraction
from pathlib import Path

import pytest

from app.domain import anim_render as ar
from app.domain import camera as C
from app.domain import camera_store as CS
from tests.conftest import make_project
from tests.test_avep1_i3_animation_commands import _clip
from tests.test_c4b_shot_generate import _commit, _preview, _scene, _shot
from tests.test_c5a_timeline import _detail, _insert, _tl, _video

TOL = 1e-6  # the animation contract's absolute tolerance, preserved


# ── helpers ─────────────────────────────────────────────────────────

def _cameras(client, pid):
    r = client.get(f"/api/projects/{pid}/cameras")
    assert r.status_code == 200, r.text
    return r.json()


def _camera(client, pid, cid):
    r = client.get(f"/api/projects/{pid}/cameras/{cid}")
    assert r.status_code == 200, r.text
    return r.json()


def _mkcam(client, pid, name="Cam", spec=None, expect=200, **kw):
    payload = {"name": name, **kw}
    if spec is not None:
        payload["spec"] = spec
    return _commit(client, pid, "camera.create", payload, expect=expect)


def _cam_id(client, pid, name="Cam"):
    return next(i["id"] for i in _cameras(client, pid)
                if i["name"] == name)


def _assign(client, pid, tid, camera_id, shot_id=None, expect=200):
    return _commit(client, pid, "timeline.camera.assign",
                   {"timeline_id": tid, "shot_id": shot_id,
                    "camera_id": camera_id}, expect=expect)


def _unassign(client, pid, tid, shot_id=None, expect=200):
    return _commit(client, pid, "timeline.camera.unassign",
                   {"timeline_id": tid, "shot_id": shot_id},
                   expect=expect)


def _cam_of_clip(client, pid, tid, cid):
    c = next(c for c in _detail(client, pid, tid)["clips"]
             if c["id"] == cid)
    return c.get("camera")


def _spec(**channels):
    return {"version": 1, "channels": channels, "path": None}


def _static(v, enabled=True):
    return {"static_value": v, "keys": [], "enabled": enabled}


def _shot_clip(client, pid, tid, sha="c0" * 32, name="sc.mp4"):
    """A clip carrying shot provenance — the assignment anchor."""
    sc = _scene(client, pid, f"S-{name}")["scene"]
    sh = _shot(client, pid, sc["id"], f"sh-{name}")["shot"]
    _insert(client, pid, tid, _video(client, pid, name, sha=sha),
            shot_id=sh["id"], scene_id=sc["id"])
    c = _detail(client, pid, tid)["clips"][-1]
    return c["id"], sh["id"]


def _blob_sha(tmp_path):
    """A real on-disk blob matching the _video row convention —
    export packs ready AssetFiles by streaming bytes that must hash
    to the row's sha256."""
    import hashlib
    payload = b"v" * 100  # _video hardcodes byte_size=100
    sha = hashlib.sha256(payload).hexdigest()
    blob = tmp_path / "data" / "blobs" / sha[:2] / "v"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(payload)
    return sha


# ── shared conformance vectors ──────────────────────────────────────

VECTORS = json.loads(
    (Path(__file__).parent / "data"
     / "camera_conformance_vectors.json").read_text())

_MAX_ERR: dict[str, float] = {}


def _close(got, want, kind="param"):
    """abs+rel error against the declared tolerance; the assert lives
    in the caller so failures name the case."""
    return abs(got - want)


def test_shared_conformance_vectors():
    """All vector cases — expected values come from the independent
    reference generator (tests/fixtures/gen_camera_vectors.py), never
    from the implementation under test. The TS mirror asserts the same
    file (cameraEval.test.ts)."""
    from app.domain import spatial as S
    for case in VECTORS["cases"]:
        kind = case["kind"]
        if kind == "matrix":
            m = C.camera_matrix(case["params"], *case["comp"])
            d = max(abs(g - e) for g, e in zip(m, case["expected"]))
        elif kind == "corners":
            got = C.frame_corners(case["params"], *case["comp"])
            d = max(abs(g - e)
                    for (gx, gy), (ex, ey)
                    in zip(got, case["expected"])
                    for g, e in ((gx, ex), (gy, ey)))
        elif kind == "params_eval":
            got = C.eval_params(case["spec"], case["frame"])
            d = max(abs(got[p] - case["expected"][p])
                    for p in case["expected"])
        elif kind == "camera_eval":
            doc = S.parse_path_geometry(case["path"])
            ev = C.eval_camera(case["spec"], case["frame"],
                               path_doc=doc)
            e = case["expected"]
            d = max(abs(ev["params"][p] - e["params"][p])
                    for p in e["params"])
            if e["path"] is not None:
                d = max(d, *[abs(ev["path"][k] - e["path"][k])
                             for k in ("u", "dx", "dy",
                                       "rotation_delta_deg")])
        elif kind == "neutral":
            got = C.is_neutral(case["params"])
            assert got == case["expected"], case["name"]
            continue
        else:  # pragma: no cover — vector-file evolution guard
            raise AssertionError(f"unknown case kind {kind!r}")
        assert d <= VECTORS["declared_tolerances"]["param_abs"], (
            f"{case['kind']}/{case['name']}: err {d}")
        _MAX_ERR[kind] = max(_MAX_ERR.get(kind, 0.0), d)
    assert _MAX_ERR, "no conformance cases ran"
    for _k, _e in _MAX_ERR.items():
        print(f"maxerr[{_k}] = {_e:.3e}")


# ── A: contract — independent geometric fixtures ────────────────────

def _params(**kw):
    p = dict(C.NEUTRAL_PARAMS)
    p.update(kw)
    return p


def test_neutral_is_identity():
    """Neutral params produce the exact identity affine — screen(p)=p."""
    m = C.camera_matrix(_params(), 1920, 1080)
    assert m == (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    for p in ((0, 0), (960, 540), (1919.5, 1079.25), (-40, 2000)):
        x, y = C.apply_matrix(m, *p)
        assert abs(x - p[0]) <= TOL and abs(y - p[1]) <= TOL
    assert C.is_neutral(_params())


def test_translation_look_at():
    """cx/cy shift the look-at; screen maps L onto the screen center."""
    p = _params(cx=100.0, cy=-40.0)
    assert C.look_at(p, 1920, 1080) == (1060.0, 500.0)
    # screen(L) = C — derived: screen = C + (p − P), P = L (anchor 0)
    x, y = C.apply_matrix(C.camera_matrix(p, 1920, 1080), 1060.0, 500.0)
    assert abs(x - 960.0) <= TOL and abs(y - 540.0) <= TOL
    # pure translation moves every comp point by −(cx, cy)
    x, y = C.apply_matrix(C.camera_matrix(p, 1920, 1080), 0.0, 0.0)
    assert abs(x + 100.0) <= TOL and abs(y - 40.0) <= TOL
    assert not C.is_neutral(p)


def test_zoom_visible_extent():
    """zoom=2 frames half the comp in each dimension about the center."""
    corners = C.frame_corners(_params(zoom=2.0), 1920, 1080)
    # independent: inv maps screen rect → comp; (0,0)→(480,270), …
    exp = [[480.0, 270.0], [1440.0, 270.0],
           [1440.0, 810.0], [480.0, 810.0]]
    for got, e in zip(corners, exp):
        assert abs(got[0] - e[0]) <= TOL
        assert abs(got[1] - e[1]) <= TOL
    vr = C.visible_rect(_params(zoom=2.0), 1920, 1080)
    assert vr["width"] == 960.0 and vr["height"] == 540.0
    assert vr["center"] == [960.0, 540.0]


def test_rotation_90_degrees():
    """θ=90 (CCW camera roll): the world rotates −90 in frame; the
    framed rect stands on edge — 1080 wide × 1920 tall."""
    corners = C.frame_corners(_params(rotation_deg=90.0), 1920, 1080)
    # R(−90):(x,y)→(y,−x); inverse comp(s)=C+R(90)(s−C), R(90):(x,y)→(−y,x)
    # s=(0,0) → C+(540,−960) = (1500,−420); (1920,0) → (1500,1500);
    # (1920,1080) → (420,1500); (0,1080) → (420,−420)
    exp = [[1500.0, -420.0], [1500.0, 1500.0],
           [420.0, 1500.0], [420.0, -420.0]]
    for got, e in zip(corners, exp):
        assert abs(got[0] - e[0]) <= TOL
        assert abs(got[1] - e[1]) <= TOL


def test_pivot_anchor_rotation():
    """anchor=(100,0) rotates about P = L + anchor, not about L."""
    p = _params(rotation_deg=90.0, anchor_x=100.0)
    corners = C.frame_corners(p, 1920, 1080)
    # comp(s) = P + R(90)(s − C − (P−L)); P−L=(100,0)
    # s=(0,0): (−1060,−540) →R90→ (540,−1060) → +(1060,540) = (1600,−520)
    exp0 = [1600.0, -520.0]
    assert abs(corners[0][0] - exp0[0]) <= TOL
    assert abs(corners[0][1] - exp0[1]) <= TOL
    # the pivot stays fixed: screen(P) = C + z(P−L) → inv(C+(P−L)) = P
    inv = C.invert_matrix(C.camera_matrix(p, 1920, 1080))
    x, y = C.apply_matrix(inv, 960.0 + 100.0, 540.0)
    assert abs(x - 1060.0) <= TOL and abs(y - 540.0) <= TOL


def test_aspect_aware_dimensions():
    """The visible rect inherits comp aspect — a 4:3 comp at the same
    zoom frames a different absolute extent than 16:9."""
    w16 = C.visible_rect(_params(zoom=2.0), 1920, 1080)
    w43 = C.visible_rect(_params(zoom=2.0), 1440, 1080)
    assert w16["width"] / w16["height"] == pytest.approx(16 / 9)
    assert w43["width"] / w43["height"] == pytest.approx(4 / 3)
    assert w43["width"] == 720.0 and w43["height"] == 540.0


def test_matrix_invert_roundtrip():
    """invert ∘ forward = identity for a fully-loaded camera."""
    p = _params(cx=33.5, cy=-71.25, zoom=2.75,
                rotation_deg=33.0, anchor_x=80.0, anchor_y=-45.0)
    m = C.camera_matrix(p, 1920, 1080)
    inv = C.invert_matrix(m)
    for s in ((0, 0), (960, 540), (1919.9, 1079.9), (100.25, 900.75)):
        fx, fy = C.apply_matrix(m, *s)
        rx, ry = C.apply_matrix(inv, fx, fy)
        assert abs(rx - s[0]) <= TOL
        assert abs(ry - s[1]) <= TOL


def test_transform_composition_order():
    """Full composition: translate+zoom+roll+pivot evaluated by hand
    — screen = C + z·R(−θ)(p−P) + z(P−L)."""
    p = _params(cx=10.0, cy=0.0, zoom=2.0, rotation_deg=90.0,
                anchor_x=50.0)
    L = (970.0, 540.0)
    P = (1020.0, 540.0)
    # comp point q = P + (0,100): R(−90)(0,100) = (100,0)
    q = (1020.0, 640.0)
    exp = (960.0 + 2.0 * 100.0 + 2.0 * 50.0,
           540.0 + 2.0 * 0.0 + 2.0 * 0.0)
    x, y = C.apply_matrix(C.camera_matrix(p, 1920, 1080), *q)
    assert abs(x - exp[0]) <= TOL and abs(y - exp[1]) <= TOL
    assert C.look_at(p, 1920, 1080) == L and P == (1010.0 + 10.0, 540.0)


def test_neutral_equivalence_tolerance():
    """Sub-tolerance deviation still resolves neutral; beyond → not."""
    assert C.is_neutral(_params(zoom=1.0 + 4e-7))
    assert not C.is_neutral(_params(zoom=1.0 + 4e-6))
    assert C.is_neutral(_params(rotation_deg=5e-7))
    assert not C.is_neutral(_params(rotation_deg=5e-5))


# ── A: schema validation ────────────────────────────────────────────

def test_spec_validation_rejects_malformed():
    for bad in (None, [], "x", {"version": 0}, {"version": 2},
                {"version": 1, "bogus": 1},
                {"version": 1, "channels": []},
                {"version": 1, "channels": {"nope": {}}},
                {"version": 1, "channels": {"zoom": {"weird": 1}}},
                {"version": 1, "channels": {"zoom": {"enabled": "y"}}},
                {"version": 1, "channels": {"zoom": {"keys": {}}}}):
        with pytest.raises(C.CameraError):
            C.validate_spec(bad)


def test_spec_validation_bounds():
    """Finite + per-param authored bounds; zoom strictly positive."""
    for bad_v in (0.0, -1.0, 1e-5, 1e5, float("nan"), float("inf")):
        with pytest.raises(C.CameraError):
            C.validate_spec(_spec(zoom={"static_value": bad_v,
                                        "keys": [],
                                        "enabled": True}))
    for bad_p, v in (("rotation_deg", 40000.0), ("cx", 2e6),
                     ("cy", float("-inf")), ("anchor_x", -2e6)):
        with pytest.raises(C.CameraError):
            C.validate_spec(_spec(**{bad_p: _static(v)}))
    # keyframed values are bound-checked identically
    with pytest.raises(C.CameraError):
        C.validate_spec(_spec(zoom={
            "static_value": None, "enabled": True,
            "keys": [{"id": "k", "frame": 0, "value": 0.0}]}))
    # boundary values pass
    ok = C.validate_spec(_spec(zoom=_static(1e-4),
                               rotation_deg=_static(36000.0),
                               cx=_static(-1e6)))
    assert ok["channels"]["zoom"]["static_value"] == 1e-4


def test_channel_mechanics_via_carrier():
    """Keys validate through the animation contract (ordering, interp,
    curve metadata) with camera-param bound enforcement on top."""
    good = C.validate_spec(_spec(cx={
        "static_value": None, "enabled": True,
        "keys": [{"id": "k0", "frame": 0, "value": 0.0,
                  "interp": "linear"},
                 {"id": "k1", "frame": 24, "value": 96.0,
                  "interp": "bezier",
                  "curve": {"in": {"mode": "manual", "s": 0.5,
                                   "w": 0.4},
                            "out": {"mode": "flat"}}}]}))
    assert len(good["channels"]["cx"]["keys"]) == 2
    with pytest.raises(C.CameraError):      # unknown interp
        C.validate_spec(_spec(cx={
            "static_value": None, "enabled": True,
            "keys": [{"id": "k", "frame": 0, "value": 0.0,
                      "interp": "teleport"}]}))


def test_eval_params_static_and_keys():
    """Static + keyframed evaluation over the shot-local domain."""
    spec = _spec(zoom=_static(1.5),
                 cx={"static_value": None, "enabled": True,
                     "keys": [{"id": "a", "frame": 0, "value": 0.0},
                              {"id": "b", "frame": 48,
                               "value": 96.0}]})
    v = C.eval_params(spec, 12)
    assert v["zoom"] == 1.5
    assert v["cx"] == pytest.approx(24.0)   # linear 0→96 over 48f
    assert v["cy"] == 0.0                   # unwritten → neutral
    # a disabled channel falls back to its static value
    spec2 = _spec(cx={"static_value": 7.0, "enabled": False,
                      "keys": [{"id": "a", "frame": 0, "value": 0.0},
                               {"id": "b", "frame": 48, "value": 96.0}]})
    assert C.eval_params(spec2, 24)["cx"] == 7.0


def test_eval_limit_bounded():
    """Aggregate evaluation bound is enforced."""
    spec = C.empty_spec()
    with pytest.raises(C.CameraError):
        C.eval_camera_range(spec, list(range(5000)))


# ── B: spatial path reuse ───────────────────────────────────────────

def _path_geo():
    return {"version": 1, "closed": False,
            "nodes": [{"id": "a", "x": 0.0, "y": 0.0},
                      {"id": "b", "x": 200.0, "y": 0.0}],
            "segments": [{"id": "s1", "kind": "linear"}]}


def test_path_binding_validated_by_spatial_contract():
    """The embedded binding is a spatialbind/v1 sub-document — the
    unchanged spatial validator owns its semantics."""
    from app.domain import spatial as S
    pb = {"version": 1, "enabled": True, "path_id": "p1",
          "mode": "parametric", "direction": "forward",
          "orientation": "none", "orientation_offset_deg": 0.0,
          "time_domain": "clip_local", "origin_tl_frames": 0,
          "static_progress": None, "keys": []}
    spec = C.validate_spec({"version": 1, "channels": {}, "path": pb})
    assert spec["path"]["path_id"] == "p1"
    with pytest.raises(C.CameraError):
        C.validate_spec({"version": 1, "channels": {},
                         "path": {"version": 1, "enabled": True,
                                  "path_id": "p1",
                                  "mode": "sideways"}})
    with pytest.raises(S.SpatialError):
        S.validate_binding_state({"mode": "sideways"})


# ── C: library, assignment, deterministic resolution ────────────────

def test_camera_library_crud(client):
    pid = make_project(client)["id"]
    _mkcam(client, pid, "Wide")
    _mkcam(client, pid, "CU", spec=_spec(zoom=_static(2.0)))
    cams = _cameras(client, pid)
    assert [c["name"] for c in cams] == ["CU", "Wide"]  # name-ordered
    cu = next(c for c in cams if c["name"] == "CU")
    assert cu["contract"] == "cameraspec/v1"
    assert cu["spec"]["channels"]["zoom"]["static_value"] == 2.0
    assert _camera(client, pid, cu["id"])["name"] == "CU"
    # duplicate → independent identity, spec carried
    _commit(client, pid, "camera.duplicate",
            {"camera_id": cu["id"], "name": "CU2"})
    c2 = next(c for c in _cameras(client, pid) if c["name"] == "CU2")
    assert c2["id"] != cu["id"]
    assert c2["spec"]["channels"]["zoom"]["static_value"] == 2.0


def test_assignment_resolution_order(client):
    """Shot-scoped assignment wins; fallback covers unassigned shots;
    nothing assigned → camera null (never a guess)."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid, sid = _shot_clip(client, pid, t["id"])
    cid2 = _clip(client, pid, t["id"], sha="d" * 64, name="free.mp4")
    _mkcam(client, pid, "ShotCam")
    _mkcam(client, pid, "Fallback")
    shot_cam = _cam_id(client, pid, "ShotCam")
    fb = _cam_id(client, pid, "Fallback")
    # nothing assigned → null
    assert _cam_of_clip(client, pid, t["id"], cid)["camera"] is None
    # fallback only → shotless clip resolves it; shot clip still no
    _assign(client, pid, t["id"], fb)
    assert _cam_of_clip(client, pid, t["id"], cid2)[
        "camera"]["id"] == fb
    assert _cam_of_clip(client, pid, t["id"], cid)[
        "camera"]["id"] == fb   # shot with no shot-assign → fallback
    # shot-scoped wins
    _assign(client, pid, t["id"], shot_cam, shot_id=sid)
    st = _cam_of_clip(client, pid, t["id"], cid)
    assert st["camera"]["id"] == shot_cam and st["source"] == "shot"
    assert _cam_of_clip(client, pid, t["id"], cid2)[
        "source"] == "timeline"
    # replace is declared (same scope re-pointed, one row)
    _mkcam(client, pid, "Second")
    _assign(client, pid, t["id"], _cam_id(client, pid, "Second"),
            shot_id=sid)
    st = _cam_of_clip(client, pid, t["id"], cid)
    assert st["camera"]["name"] == "Second"
    assert len([a for a in _detail(client, pid, t["id"])
                ["camera_assignments"] if a["shot_id"] == sid]) == 1
    # unassign restores the fallback resolution
    _unassign(client, pid, t["id"], shot_id=sid)
    assert _cam_of_clip(client, pid, t["id"], cid)[
        "camera"]["id"] == fb


def test_disabled_camera_resolves_inert(client):
    """An assigned-but-disabled camera reports its committed state yet
    evaluates neutral — never silently omitted, never applied."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid, sid = _shot_clip(client, pid, t["id"])
    _mkcam(client, pid, "Off", spec=_spec(zoom=_static(3.0)),
           enabled=False)
    _assign(client, pid, t["id"], _cam_id(client, pid, "Off"),
            shot_id=sid)
    st = _cam_of_clip(client, pid, t["id"], cid)
    assert st["camera"]["enabled"] is False
    with client.app.state.session_factory() as s:
        from app.db.models import Timeline, TimelineClip
        tl = s.get(Timeline, t["id"])
        clip = s.get(TimelineClip, cid)
        ev = CS.eval_clip_camera(s, tl, clip, 0, 1920, 1080)
        assert ev["neutral"] and not ev["enabled"]
        assert ev["params"]["zoom"] == 1.0


def test_active_camera_endpoint(client):
    """Deterministic per-frame resolution over the real API."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid, sid = _shot_clip(client, pid, t["id"])
    _mkcam(client, pid, "A", spec=_spec(zoom=_static(2.0)))
    _assign(client, pid, t["id"], _cam_id(client, pid, "A"),
            shot_id=sid)
    r = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                   "/active-camera?frame=10")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["camera_id"] == _cam_id(client, pid, "A")
    assert d["source"] == "shot" and d["channel_frame"] == 10
    assert d["evaluated"]["params"]["zoom"] == 2.0
    # a frame beyond every clip → timeline fallback → nothing assigned
    d2 = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                    "/active-camera?frame=99999").json()
    assert d2["camera_id"] is None and d2["source"] is None


# ── G: governed UCC ─────────────────────────────────────────────────

def test_preview_does_not_mutate(client):
    pid = make_project(client)["id"]
    p = _preview(client, pid, "camera.create", {"name": "V"})
    assert p["command"]["command_type"] == "camera.create"
    assert _cameras(client, pid) == []
    _mkcam(client, pid, "V")
    cam = _cam_id(client, pid, "V")
    p = _preview(client, pid, "camera.update",
                 {"camera_id": cam, "name": "V2"})
    assert p["resolved_camera"]["name"] == "V"   # pins current doc
    assert _camera(client, pid, cam)["name"] == "V"


def test_revision_pin_stale_refusal(client):
    """expected_camera_revision binds the commit to the previewed doc."""
    pid = make_project(client)["id"]
    _mkcam(client, pid, "P")
    cam = _cam_id(client, pid, "P")
    _commit(client, pid, "camera.update",
            {"camera_id": cam, "name": "P2"})
    r = _commit(client, pid, "camera.update",
                {"camera_id": cam, "name": "P3",
                 "expected_camera_revision": 1}, expect=422)
    assert "revision conflict" in r.text
    # correct pin passes
    _commit(client, pid, "camera.update",
            {"camera_id": cam, "name": "P3",
             "expected_camera_revision": 2})
    assert _camera(client, pid, cam)["revision"] == 3


def test_envelope_and_ownership_refusals(client):
    pid = make_project(client)["id"]
    other = make_project(client, "Other")["id"]
    _mkcam(client, pid, "Mine")
    cam = _cam_id(client, pid, "Mine")
    # cross-project camera → 404
    r = _commit(client, other, "camera.update",
                {"camera_id": cam, "name": "X"}, expect=404)
    assert "not found in this project" in r.text
    # unknown payload fields → 422
    _commit(client, pid, "camera.update",
            {"camera_id": cam, "name": "X", "surprise": 1}, expect=422)
    t = _tl(client, pid)
    _commit(client, pid, "timeline.camera.assign",
            {"timeline_id": t["id"], "camera_id": cam, "bogus": 1},
            expect=422)
    # unknown camera id → 404
    _commit(client, pid, "timeline.camera.assign",
            {"timeline_id": t["id"], "camera_id": "nope"}, expect=404)
    # unassign with nothing assigned → 422
    _commit(client, pid, "timeline.camera.unassign",
            {"timeline_id": t["id"]}, expect=422)
    # camera.delete while assigned → 422 (RESTRICT discipline)
    _assign(client, pid, t["id"], cam)
    r = _commit(client, pid, "camera.delete", {"camera_id": cam},
                expect=422)
    assert "unassign" in r.text
    _unassign(client, pid, t["id"])
    _commit(client, pid, "camera.delete", {"camera_id": cam})
    assert _cameras(client, pid) == []


def test_ops_plan_commit(client):
    """camera.ops stages real keyframe edits through the governed
    path; eval reflects them."""
    pid = make_project(client)["id"]
    _mkcam(client, pid, "Op")
    cam = _cam_id(client, pid, "Op")
    p = _preview(client, pid, "camera.ops",
                 {"camera_id": cam,
                  "operations": [{"op": "key.set", "param": "zoom",
                                  "frame": 24, "value": 2.0}]})
    assert p["resolved_camera"]["operations"][0][
        "action"] == "create_key"
    _commit(client, pid, "camera.ops",
            {"camera_id": cam,
             "operations": [{"op": "key.set", "param": "zoom",
                             "frame": 24, "value": 2.0}]})
    ch = _camera(client, pid, cam)["spec"]["channels"]["zoom"]
    assert len(ch["keys"]) == 1 and ch["keys"][0]["value"] == 2.0
    # static write + reset
    _commit(client, pid, "camera.ops",
            {"camera_id": cam,
             "operations": [{"op": "cam.static", "param": "cx",
                             "value": 50.0},
                            {"op": "cam.reset",
                             "params": ["zoom"], "clear_keys": True,
                             "reset_statics": True}]})
    spec = _camera(client, pid, cam)["spec"]
    assert spec["channels"]["cx"]["static_value"] == 50.0
    zc = spec["channels"].get("zoom")
    assert zc is None or zc["keys"] == [] and zc["static_value"] is None


def test_ops_path_bind_commits_disabled(client):
    """path.bind embeds a DISABLED binding — activation is a separate
    governed path.enable op (spatialbind/v1 convention; the UI labels
    the control 'Bind path (disabled)'). Regression for the WebView2-K
    defect where bind committed enabled."""
    pid = make_project(client)["id"]
    _mkcam(client, pid, "B")
    cam = _cam_id(client, pid, "B")
    from tests.test_avep3_i1_spatial import _mkpath, _path_id
    _mkpath(client, pid, "p", geo=_path_geo())
    path = _path_id(client, pid, "p")
    _commit(client, pid, "camera.ops",
            {"camera_id": cam,
             "operations": [{"op": "path.bind", "path_id": path}]})
    pb = _camera(client, pid, cam)["spec"]["path"]
    assert pb["path_id"] == path and pb["enabled"] is False
    _commit(client, pid, "camera.ops",
            {"camera_id": cam,
             "operations": [{"op": "path.enable", "enabled": True}]})
    assert _camera(client, pid, cam)["spec"]["path"]["enabled"] is True
    _commit(client, pid, "camera.ops",
            {"camera_id": cam,
             "operations": [{"op": "path.unbind"}]})
    assert _camera(client, pid, cam)["spec"]["path"] is None


# ── H: persistence, undo, duplication, deletion, backup ─────────────

def test_timeline_undo_restores_assignments(client):
    """Assignments ride the timeline snapshot/undo stack like
    crossfades."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid, sid = _shot_clip(client, pid, t["id"])
    _mkcam(client, pid, "U")
    cam = _cam_id(client, pid, "U")
    _assign(client, pid, t["id"], cam, shot_id=sid)
    rev = _detail(client, pid, t["id"])["revision"]
    _commit(client, pid, "timeline.undo", {"timeline_id": t["id"]})
    assert _cam_of_clip(client, pid, t["id"], cid)["camera"] is None
    _commit(client, pid, "timeline.redo", {"timeline_id": t["id"]})
    st = _cam_of_clip(client, pid, t["id"], cid)
    assert st["camera"]["id"] == cam and st["source"] == "shot"


def test_project_duplicate_remaps(client):
    """Camera library + shot assignments duplicate to independent
    identities; embedded path refs remap to the copied paths."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid, sid = _shot_clip(client, pid, t["id"])
    from tests.test_avep3_i1_spatial import _mkpath, _path_id
    _mkpath(client, pid, name="Dolly", geo=_path_geo())
    path_id = _path_id(client, pid, "Dolly")
    _mkcam(client, pid, "Dup", spec={
        "version": 1, "channels": {},
        "path": {"version": 1, "enabled": True, "path_id": path_id,
                 "mode": "parametric", "direction": "forward",
                 "orientation": "none", "orientation_offset_deg": 0.0,
                 "time_domain": "clip_local", "origin_tl_frames": 0,
                 "static_progress": None, "keys": []}})
    cam = _cam_id(client, pid, "Dup")
    _assign(client, pid, t["id"], cam, shot_id=sid)
    _commit(client, pid, "project.duplicate", {"name": "Copy"})
    r = client.get("/api/projects")
    pid2 = next(p["id"] for p in r.json()
                if p.get("name") == "Copy" and p["id"] != pid)
    cams2 = _cameras(client, pid2)
    assert len(cams2) == 1 and cams2[0]["id"] != cam
    pb = cams2[0]["spec"]["path"]
    assert pb["path_id"] != path_id          # remapped to copied path
    tls2 = client.get(f"/api/projects/{pid2}/timelines").json()
    d2 = _detail(client, pid2, tls2[0]["id"])
    assert d2["camera_assignments"]
    a2 = d2["camera_assignments"][0]
    assert a2["camera_id"] == cams2[0]["id"]
    assert a2["shot_id"] not in (None, sid)


def test_timeline_duplicate_carries_assignments(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid, sid = _shot_clip(client, pid, t["id"])
    _mkcam(client, pid, "T")
    _assign(client, pid, t["id"], _cam_id(client, pid, "T"),
            shot_id=sid)
    _commit(client, pid, "timeline.duplicate", {"timeline_id": t["id"],
                                                "name": "T2"})
    tls = client.get(f"/api/projects/{pid}/timelines").json()
    t2 = next(x for x in tls if x["name"] == "T2")
    d2 = _detail(client, pid, t2["id"])
    assert len(d2["camera_assignments"]) == 1
    assert d2["camera_assignments"][0]["shot_id"] == sid  # same shot


def test_backup_v12_roundtrip(client, tmp_path):
    """Cameras + assignments ride the package with identity remapping;
    embedded path refs remap to the restored path."""
    from tests.test_avep3_i1_spatial import _mkpath, _path_id
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid, sid = _shot_clip(client, pid, t["id"], sha=_blob_sha(tmp_path))
    _mkpath(client, pid, name="Trk", geo=_path_geo())
    path_id = _path_id(client, pid, "Trk")
    _mkcam(client, pid, "BCam", spec={
        "version": 1,
        "channels": {"zoom": _static(1.25)},
        "path": {"version": 1, "enabled": True, "path_id": path_id,
                 "mode": "parametric", "direction": "forward",
                 "orientation": "none", "orientation_offset_deg": 0.0,
                 "time_domain": "clip_local", "origin_tl_frames": 0,
                 "static_progress": None, "keys": []}})
    cam = _cam_id(client, pid, "BCam")
    _assign(client, pid, t["id"], cam, shot_id=sid)

    from tests.conftest import wait_for_job
    _commit(client, pid, "backup.export", {"kind": "backup"})
    job = client.get(f"/api/projects/{pid}/jobs").json()[-1]
    done = wait_for_job(client, pid, job["id"], timeout=120)
    assert done["status"] == "succeeded", done.get("error") or done
    pkg = Path(done["result_json"]["package_path"])
    with zipfile.ZipFile(pkg) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["format_version"] == 17
    assert len(manifest["entities"]["cameras"]) == 1
    assert len(manifest["entities"]["camera_assignments"]) == 1

    r = client.post("/api/packages/import",
                    json={"package_path": str(pkg)})
    assert r.status_code == 200, r.text
    done = wait_for_job(client, r.json()["project_id"],
                        r.json()["job_id"], timeout=120)
    assert done["status"] == "succeeded", done.get("error") or done
    pid2 = r.json()["project_id"]
    cams2 = _cameras(client, pid2)
    assert len(cams2) == 1 and cams2[0]["id"] != cam
    assert cams2[0]["spec"]["path"]["path_id"] != path_id
    assert cams2[0]["spec"]["channels"]["zoom"][
        "static_value"] == 1.25
    tls2 = client.get(f"/api/projects/{pid2}/timelines").json()
    a2 = _detail(client, pid2, tls2[0]["id"])["camera_assignments"][0]
    assert a2["camera_id"] == cams2[0]["id"]
    assert a2["timeline_id"] == tls2[0]["id"]


def test_legacy_project_neutral(client):
    """A project with no camera data reads everywhere as absent —
    no camera keys fabricated, EDL v1 unchanged."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid = _clip(client, pid, t["id"])
    st = _cam_of_clip(client, pid, t["id"], cid)
    assert st == {"version": 1, "camera": None, "assignment": None,
                  "source": None, "follow": None, "trackcamera": None}
    e = client.get(f"/api/projects/{pid}/timelines/{t['id']}/edl"
                   ).json()
    assert e["format"] == "ade-edl/1"      # no camera → stays v1


# ── I: honest refusal surfaces ──────────────────────────────────────

def test_check_clip_renderable_admits_enabled_camera():
    """I5 — an enabled camera is no longer a per-clip refusal: it
    renders through the program-level camera admission
    (``motion_render.program_camera``). check_clip_renderable admits
    enabled/disabled/absent uniformly."""
    c = {"clip_id": "c1", "occ_end_frame": 72,
         "animation": {"channels": []},
         "camera": {"camera": {"enabled": True, "id": "cam1"}}}
    ar.check_clip_renderable(c, Fraction(24, 1))
    for inert in ({"camera": {"enabled": False, "id": "cam1"}},
                  {"camera": None}, {}):
        ar.check_clip_renderable(
            {"clip_id": "c1", "occ_end_frame": 72,
             "animation": {"channels": []},
             "camera": inert.get("camera")}, Fraction(24, 1))


def test_export_validate_admits_enabled_camera(client):
    """I5 — the adapter validate surface admits a committed enabled
    camera on the v2 document (the program-level admission evaluates
    it); the honest refusal is now the v1-shaped-document guard."""
    from app.adapters import timeline_export as te
    adapter = te.TimelineExportAdapter(None, None, None)
    cam = {"camera": {"id": "cam9", "enabled": True,
                      "spec": {"version": 1,
                               "channels": {"zoom":
                                            {"static_value": 2.0,
                                             "keys": [],
                                             "enabled": True}},
                               "path": None}},
            "follow": None}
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
    # v2 — full admission runs; an evaluable camera produces no error.
    req = {"profile": "source",
           "edl": dict(base, format="ade-edl/2")}
    errs = asyncio.run(adapter.validate(req))
    assert not any("camera" in e for e in errs), errs
    # v1-shaped document + enabled state — the v1 format cannot
    # express it; refused closed (never a silent pre-camera render).
    req1 = {"profile": "source",
            "edl": dict(base, format="ade-edl/1")}
    errs1 = asyncio.run(adapter.validate(req1))
    assert any("camera" in e for e in errs1)


def test_edl_v2_carries_camera_block(client):
    """Committed camera state serializes on the v2 clip; v1 stays
    clean of it; the enabled case is committed-renderable state for
    export (I5 — it routes the request to the v2 render program)."""
    pid = make_project(client)["id"]
    t = _tl(client, pid)
    cid, sid = _shot_clip(client, pid, t["id"])
    _mkcam(client, pid, "E", spec=_spec(zoom=_static(1.5)),
           enabled=False)
    _assign(client, pid, t["id"], _cam_id(client, pid, "E"),
            shot_id=sid)
    e1 = client.get(f"/api/projects/{pid}/timelines/{t['id']}/edl"
                    ).json()
    assert e1["format"] == "ade-edl/1"
    assert "camera" not in e1["clips"][0]
    e2 = client.get(f"/api/projects/{pid}/timelines/{t['id']}/edl"
                    "?version=2").json()
    cb = next(c for c in e2["clips"] if c["clip_id"] == cid)["camera"]
    assert cb["camera"]["id"] == _cam_id(client, pid, "E")
    assert cb["source"] == "shot"
    # enabled committed camera → the export-request EDL routes to v2
    _commit(client, pid, "camera.update",
            {"camera_id": _cam_id(client, pid, "E"),
             "enabled": True})
    p = _preview(client, pid, "timeline.export",
                 {"timeline_id": t["id"], "profile": "source"})
    assert p["resolved_timeline"]["edl_sha256"]  # preview computes
    e2b = client.get(f"/api/projects/{pid}/timelines/{t['id']}/edl"
                     "?version=2").json()
    cb2 = next(c for c in e2b["clips"]
               if c["clip_id"] == cid)["camera"]
    assert cb2["camera"]["enabled"] is True


def test_migration_0036_additive_idempotent(settings):
    """0036 creates exactly the two camera tables on any predecessor;
    re-upgrade on a stamped old head stays idempotent."""
    import sqlalchemy as sa
    from alembic import command as alembic_command
    from alembic.config import Config

    from app.db.session import create_engine_for
    from app.main import _alembic_script_location, run_migrations

    run_migrations(settings.db_url)
    engine = create_engine_for(settings.db_url)
    names = set(sa.inspect(engine).get_table_names())
    assert {"cameras", "camera_assignments"} <= names
    cols = {c["name"] for c in sa.inspect(
        engine).get_columns("cameras")}
    assert {"id", "project_id", "name", "contract", "enabled",
            "spec_json", "revision", "created_at",
            "updated_at"} <= cols
    acols = {c["name"] for c in sa.inspect(
        engine).get_columns("camera_assignments")}
    assert {"id", "project_id", "timeline_id", "shot_id",
            "camera_id", "created_at", "updated_at"} <= acols
    # stamp an old head on a DB missing the tables → upgrade rebuilds
    for tbl in ("camera_assignments", "cameras"):
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP TABLE {tbl}")
    cfg = Config()
    cfg.set_main_option("script_location",
                        str(_alembic_script_location()))
    cfg.set_main_option("sqlalchemy.url", settings.db_url)
    alembic_command.stamp(cfg, "0035_i2")
    alembic_command.upgrade(cfg, "head")
    names = set(sa.inspect(engine).get_table_names())
    assert {"cameras", "camera_assignments"} <= names
