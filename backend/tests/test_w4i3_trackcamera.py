"""AVEP-4-I3 — tracking-assisted cameras (trackcamera/v1).

Permanent coverage: the canonical contract math (pure evaluator,
observation eligibility, spec validation) and the governed surface —
migration, CRUD commands, the full tcam.* op catalog, optimistic
revision pins, mutual exclusion with camerafollow/v1, camera-delete
RESTRICT, project duplicate/delete cascade, backup v16 id-remap,
timeline scoping, and the eval endpoint status vocabulary.

Decoded-media qualification lives in test_w4i3_trackcamera_media.py.
"""
import copy
import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from app.domain import track_camera as TC
from tests.conftest import make_project, wait_for_job
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _detail, _insert, _tl, _video
from tests.test_avep3_i3_camera import _assign, _cam_id, _mkcam, _cameras
from tests.test_w4i1_tracking import _track, _track_id, _doc_of


# ── helpers ─────────────────────────────────────────────────────────

def _bindings(client, pid):
    r = client.get(f"/api/projects/{pid}/tracking-cameras")
    assert r.status_code == 200, r.text
    return r.json()


def _binding(client, pid, bid):
    r = client.get(f"/api/projects/{pid}/tracking-cameras/{bid}")
    assert r.status_code == 200, r.text
    return r.json()


def _mkbind(client, pid, camera_id, spec=None, expect=200, **kw):
    payload = {"camera_id": camera_id, **kw}
    if spec is not None:
        payload["spec"] = spec
    _preview(client, pid, "trackcamera.create", payload,
             expect=expect)
    return _commit(client, pid, "trackcamera.create", payload,
                   expect=expect)


def _bind_id(client, pid):
    rows = _bindings(client, pid)
    return rows[-1]["id"] if rows else None


def _tcops(client, pid, bid, ops, expect=200, **kw):
    p = {"binding_id": bid, "operations": ops, **kw}
    _preview(client, pid, "trackcamera.ops", p, expect=expect)
    return _commit(client, pid, "trackcamera.ops", p, expect=expect)


def _rev(client, pid, bid):
    return _binding(client, pid, bid)["revision"]


def _eval(client, pid, tid, frame=0):
    r = client.get(
        f"/api/projects/{pid}/timelines/{tid}/trackcamera-eval",
        params={"frame": frame})
    assert r.status_code == 200, r.text
    return r.json()


def _fixture(client, pid, *, track=True):
    """clip on the base lane + camera assigned to the timeline."""
    asset = _video(client, pid)
    t = _tl(client, pid)
    _insert(client, pid, t["id"], asset)
    clip = _detail(client, pid, t["id"])["clips"][0]
    _mkcam(client, pid, "Cam")
    cam = _cam_id(client, pid, "Cam")
    _assign(client, pid, t["id"], cam)
    tid_ = None
    if track:
        _track(client, pid, asset, clip_id=clip["id"], name="hero")
        tid_ = _track_id(client, pid)
    return asset, t, clip, cam, tid_


# ── contract: spec validation ───────────────────────────────────────

def test_validate_spec_normalizes_defaults():
    spec = TC.validate_spec({"version": 1})
    assert spec["version"] == 1
    assert spec["targets"] == []
    assert spec["window"] == {"from_frame": None, "to_frame": None}
    assert spec["composition"]["preset"] == "center"
    assert spec["composition"]["strength"] == 1.0
    assert spec["smoothing"]["axes"] == "both"
    assert spec["zoom"]["enabled"] is False
    assert spec["confidence"]["min"] == 0.0
    assert spec["loss"] == {"policy": "hold_last",
                            "hold_max_frames": None,
                            "reacquire_frames": 0,
                            "min_valid_targets": 1,
                            "revision_policy": "report"}
    assert spec["override"]["contribution_enabled"] is True


def test_validate_spec_target_normalization_order():
    spec = TC.validate_spec({"version": 1, "targets": [
        {"track_id": "tb", "priority": 0},
        {"track_id": "ta", "priority": 5},
        {"track_id": "tc", "priority": 5},
    ]})
    # canonical ordering: priority desc, then track_id asc
    assert [t["track_id"] for t in spec["targets"]] \
        == ["ta", "tc", "tb"]
    t0 = spec["targets"][0]
    assert t0["weight"] == 1.0 and t0["required"] is True
    assert t0["anchor"] == {"u": 0.5, "v": 0.5}
    assert t0["track_revision"] is None and t0["clip_id"] is None


@pytest.mark.parametrize("bad", [
    {"version": 2},
    {"version": 1, "bogus": 1},
    {"version": 1, "targets": {}},
    {"version": 1, "targets": [{"track_id": "a", "nope": 1}]},
    {"version": 1, "targets": [{"track_id": ""}]},
    {"version": 1, "targets": [{"track_id": "x" * 81}]},
    {"version": 1, "targets": [{"track_id": "a"},
                               {"track_id": "a"}]},          # dup id
    {"version": 1, "targets": [{"track_id": "a",
                                "weight": 0.0}]},           # weight lo
    {"version": 1, "targets": [{"track_id": "a",
                                "anchor": {"u": 1.5}}]},    # anchor hi
    {"version": 1, "targets": [{"track_id": "a",
                                "required": "yes"}]},       # bool
    {"version": 1, "window": {"from_frame": 10, "to_frame": 4}},
    {"version": 1, "composition": {"preset": "dutch"}},
    {"version": 1, "composition": {"anchor_u": 1.5}},
    {"version": 1, "composition":
        {"headroom": {"mode": "none", "fraction": 0.2}}},
    {"version": 1, "composition":
        {"headroom": {"mode": "fraction", "fraction": 0.0}}},
    {"version": 1, "composition":
        {"lead_room": {"mode": "authored", "fraction": 0.1}}},
    {"version": 1, "composition":
        {"lead_room": {"mode": "authored", "fraction": 0.1,
                       "direction": [0.0, 0.0]}}, },
    {"version": 1, "composition":
        {"lead_room": {"mode": "auto", "fraction": 0.1,
                       "direction": "left"}}},
    {"version": 1, "composition": {"safe_margin_x": 0.5}},
    {"version": 1, "composition": {"strength": 1.1}},
    {"version": 1, "smoothing": {"axes": "diagonal"}},
    {"version": 1, "smoothing": {"damping": 1.0}},
    {"version": 1, "zoom": {"min_zoom": 2.0, "max_zoom": 1.0}},
    {"version": 1, "zoom": {"occupancy": 0.0}},
    {"version": 1, "confidence": {"min": 1.5}},
    {"version": 1, "loss": {"policy": "use_authored"}},
    {"version": 1, "loss": {"policy": "hold_last",
                            "hold_max_frames": 0}},
    {"version": 1, "loss": {"revision_policy": "hold"}},
    {"version": 1, "override": {"zoom_scale": 0.0}},
])
def test_validate_spec_refuses(bad):
    with pytest.raises(TC.TrackCameraError):
        TC.validate_spec(bad)


def test_validate_spec_target_ceiling():
    spec = TC.validate_spec({"version": 1, "targets": [
        {"track_id": f"t{i:02d}"} for i in range(32)]})
    assert len(spec["targets"]) == 32
    with pytest.raises(TC.TrackCameraError):
        TC.validate_spec({"version": 1, "targets": [
            {"track_id": f"t{i:02d}"} for i in range(33)]})


def test_spec_byte_bound():
    spec = {"version": 1, "targets": [
        {"track_id": "t" + "x" * 75, "clip_id": "c" + "x" * 75}
        for _ in range(32)]}
    with pytest.raises(TC.TrackCameraError):
        TC.validate_spec(spec)


# ── contract: observation eligibility ───────────────────────────────

def _obs(**kw):
    base = {"kind": "observed", "visible": True, "confidence": 0.9,
            "point": [10.0, 10.0]}
    base.update(kw)
    return base


def test_observation_state_eligible_kinds():
    for k in ("observed", "corrected", "interpolated", "predicted"):
        st = TC.observation_state(_obs(kind=k), conf_min=0.0,
                                  pinned_revision=None,
                                  current_revision=None)
        assert st["valid"] is True and st["state"] == k


@pytest.mark.parametrize("kind,state", [
    ("lost", "lost"), ("occluded", "occluded"),
    ("unavailable", "unavailable")])
def test_observation_state_ineligible_kinds(kind, state):
    st = TC.observation_state(_obs(kind=kind), conf_min=0.0,
                              pinned_revision=None,
                              current_revision=None)
    assert st["valid"] is False and st["state"] == state


def test_observation_state_visibility_confidence_revision():
    # hidden row → occluded even when the kind is eligible
    st = TC.observation_state(_obs(visible=False), conf_min=0.0,
                              pinned_revision=None,
                              current_revision=None)
    assert st["valid"] is False and st["state"] == "occluded"
    # confidence gate — below min refuses, NULL passes honestly
    st = TC.observation_state(_obs(confidence=0.2), conf_min=0.5,
                              pinned_revision=None,
                              current_revision=None)
    assert st["valid"] is False
    assert st["state"] == "rejected_confidence"
    st = TC.observation_state(_obs(confidence=None), conf_min=0.9,
                              pinned_revision=None,
                              current_revision=None)
    assert st["valid"] is True
    # revision pin mismatch → stale (still contributes unless strict)
    st = TC.observation_state(_obs(), conf_min=0.0,
                              pinned_revision=3, current_revision=5)
    assert st["valid"] is True and st["state"] == "stale"
    st = TC.observation_state(_obs(), conf_min=0.0,
                              pinned_revision=3, current_revision=3)
    assert st["state"] == "observed"


# ── contract: canonical evaluation ──────────────────────────────────

COMP_W, COMP_H, FPS = 160.0, 120.0, 24.0


def _base_spec(**frag):
    spec = {"version": 1,
            "targets": [{"track_id": "t1"}]}
    for k, v in frag.items():
        if isinstance(v, dict) and isinstance(spec.get(k), dict):
            spec[k].update(v)
        else:
            spec[k] = v
    return TC.validate_spec(spec)


def _resolver(x=80.0, y=60.0, bounds=None, state="observed",
              valid=True, frames=None):
    """Static or scripted comp-space observation."""
    def resolve(_target, f):
        if frames is not None:
            row = frames.get(f)
            if row is None:
                return {"valid": False, "state": "out_of_range",
                        "reason": "no observation", "confidence": None,
                        "kind": None, "src_frame": f,
                        "x": None, "y": None, "bounds": None}
            return row
        return {"valid": valid, "state": state,
                "reason": None if valid else state,
                "confidence": 0.9, "kind": "observed",
                "src_frame": f, "x": x, "y": y, "bounds": bounds}
    return resolve


def _authored(cx=0.0, cy=0.0, zoom=1.0):
    def a(_f):
        return {"cx": cx, "cy": cy, "zoom": zoom,
                "rotation_deg": 0.0, "anchor_x": 0.0, "anchor_y": 0.0}
    return a


def _evalc(spec, frame=0, resolver=None, authored=None):
    return TC.eval_trackcamera(
        spec, frame,
        resolve_obs=resolver or _resolver(),
        eval_authored=authored if authored is not None
        else _authored(),
        comp_w=COMP_W, comp_h=COMP_H, fps=FPS)


def test_eval_resolved_centers_point_target():
    # target at comp center → zero contribution (already framed)
    r = _evalc(_base_spec(), 0, _resolver(80.0, 60.0))
    assert r["status"] == "resolved"
    assert r["params"]["cx"] == pytest.approx(0.0)
    assert r["params"]["cy"] == pytest.approx(0.0)
    assert r["look_at"] == pytest.approx([80.0, 60.0])
    assert r["targets"][0]["valid"] is True
    assert r["targets"][0]["track_id"] == "t1"
    assert r["flags"]["point_only"] is True

    # off-center point → the camera looks at the target so it lands
    # on the composition anchor (screen(T) = T − L + C = anchor)
    r = _evalc(_base_spec(), 0, _resolver(40.0, 30.0))
    assert r["status"] == "resolved"
    assert r["look_at"] == pytest.approx([40.0, 30.0])
    # offset = target − anchor (D places the target at au·W, av·H)
    assert r["offset"][0] == pytest.approx(40.0 - 80.0)
    assert r["offset"][1] == pytest.approx(30.0 - 60.0)


def test_eval_composition_anchors():
    # left_third: screen(T) = T − L + C lands at u=1/3 →
    # L = T − au·W + C = 40 − 160/3 + 80
    spec = _base_spec(composition={"preset": "left_third"})
    r = _evalc(spec, 0, _resolver(40.0, 60.0))
    assert r["look_at"][0] == pytest.approx(
        40.0 - COMP_W / 3.0 + COMP_W / 2.0)
    spec = _base_spec(composition={"preset": "right_third"})
    r = _evalc(spec, 0, _resolver(120.0, 60.0))
    assert r["look_at"][0] == pytest.approx(
        120.0 - 2 * COMP_W / 3.0 + COMP_W / 2.0)


def test_eval_weighted_centroid():
    spec = _base_spec()
    spec["targets"] = [
        {"track_id": "ta", "clip_id": None, "weight": 1.0,
         "priority": 0, "required": True,
         "anchor": {"u": 0.5, "v": 0.5}, "track_revision": None},
        {"track_id": "tb", "clip_id": None, "weight": 3.0,
         "priority": 0, "required": True,
         "anchor": {"u": 0.5, "v": 0.5}, "track_revision": None}]

    def resolve(target, _f):
        pos = (40.0, 60.0) if target["track_id"] == "ta" \
            else (100.0, 60.0)
        return {"valid": True, "state": "observed", "reason": None,
                "confidence": 0.9, "kind": "observed", "src_frame": 0,
                "x": pos[0], "y": pos[1], "bounds": None}
    r = _evalc(spec, 0, resolve)
    assert r["status"] == "resolved"
    # weighted centroid = (40·1 + 100·3)/4 = 85 → offset 85−80 = 5
    assert r["offset"][0] == pytest.approx(85.0 - 80.0)


def test_eval_loss_policies():
    # hold_last: frame 3 invalid → held at last valid (frame 2 pos)
    frames = {0: _resolver(20.0, 60.0)(None, 0),
              1: _resolver(40.0, 60.0)(None, 1),
              2: _resolver(60.0, 60.0)(None, 2)}
    spec = _base_spec(loss={"policy": "hold_last"})
    r = _evalc(spec, 3, _resolver(frames=frames))
    assert r["status"] == "held" and r["flags"]["held"] is True
    # held at frame 2's contribution: D raw ≈ (60-80, 0) → offset −20
    assert r["offset"][0] == pytest.approx(-20.0)

    # authored: invalid → authored passthrough, contribution zeroed
    spec = _base_spec(loss={"policy": "authored"})
    r = _evalc(spec, 3, _resolver(frames=frames))
    assert r["status"] == "authored"
    assert r["flags"]["authored_fallback"] is True
    assert r["params"] is None          # authored params stand as-is

    # refuse: invalid at the evaluated frame → typed refusal
    spec = _base_spec(loss={"policy": "refuse"})
    r = _evalc(spec, 3, _resolver(frames=frames))
    assert r["status"] == "refused" and r["params"] is None


def test_eval_hold_max_frames_exhausts():
    frames = {0: _resolver(20.0, 60.0)(None, 0)}
    spec = _base_spec(loss={"policy": "hold_last",
                            "hold_max_frames": 2})
    r = _evalc(spec, 3, _resolver(frames=frames))
    # frame 3 is beyond the 2-frame hold bound → unavailable
    assert r["status"] == "unavailable"


def test_eval_out_of_scope_window():
    spec = _base_spec(window={"from_frame": 10, "to_frame": 20})
    r = _evalc(spec, 5)
    assert r["status"] == "out_of_scope" and r["params"] is None
    r = _evalc(spec, 25)
    assert r["status"] == "out_of_scope"
    r = _evalc(spec, 15)
    assert r["status"] == "resolved"


def test_eval_unavailable_no_valid_observation():
    spec = _base_spec(loss={"policy": "hold_last"})
    r = _evalc(spec, 0, _resolver(valid=False, state="lost"))
    assert r["status"] == "unavailable" and r["params"] is None


def test_eval_stale_revision_policies():
    stale_res = lambda _t, _f: {  # noqa: E731
        "valid": True, "state": "stale", "reason": None,
        "confidence": 0.9, "kind": "observed", "src_frame": 0,
        "x": 40.0, "y": 60.0, "bounds": None}
    spec = _base_spec(loss={"revision_policy": "strict"})
    r = _evalc(spec, 0, stale_res)
    assert r["status"] == "stale" and r["flags"]["stale"] is True
    spec = _base_spec(loss={"revision_policy": "report"})
    r = _evalc(spec, 0, stale_res)
    assert r["status"] == "resolved" and r["flags"]["stale"] is True


def test_eval_required_vs_optional_targets():
    spec = _base_spec()
    spec["targets"] = [
        {"track_id": "ta", "clip_id": None, "weight": 1.0,
         "priority": 0, "required": True,
         "anchor": {"u": 0.5, "v": 0.5}, "track_revision": None},
        {"track_id": "tb", "clip_id": None, "weight": 1.0,
         "priority": 0, "required": False,
         "anchor": {"u": 0.5, "v": 0.5}, "track_revision": None}]

    def resolve(target, _f):
        if target["track_id"] == "tb":  # optional target lost
            return {"valid": False, "state": "lost", "reason": "lost",
                    "confidence": None, "kind": "lost",
                    "src_frame": 0, "x": None, "y": None,
                    "bounds": None}
        return {"valid": True, "state": "observed", "reason": None,
                "confidence": 0.9, "kind": "observed", "src_frame": 0,
                "x": 40.0, "y": 60.0, "bounds": None}
    # optional loss still resolves on the required target alone
    r = _evalc(spec, 0, resolve)
    assert r["status"] == "resolved"
    assert r["targets"][1]["valid"] is False

    def resolve2(target, _f):
        if target["track_id"] == "ta":  # REQUIRED target lost
            return {"valid": False, "state": "lost", "reason": "lost",
                    "confidence": None, "kind": "lost",
                    "src_frame": 0, "x": None, "y": None,
                    "bounds": None}
        return {"valid": True, "state": "observed", "reason": None,
                "confidence": 0.9, "kind": "observed", "src_frame": 0,
                "x": 40.0, "y": 60.0, "bounds": None}
    spec["loss"]["policy"] = "refuse"
    r = _evalc(spec, 0, resolve2)
    assert r["status"] == "refused"


def test_eval_override_contribution_and_offsets():
    # contribution disabled → authored params stand (honest passthrough)
    spec = _base_spec(override={"contribution_enabled": False})
    authored = _authored(cx=5.0, cy=-3.0, zoom=1.5)
    r = _evalc(spec, 0, _resolver(20.0, 20.0), authored)
    assert r["offset"] == [0.0, 0.0]
    assert r["params"]["cx"] == pytest.approx(5.0)
    assert r["params"]["cy"] == pytest.approx(-3.0)
    assert r["params"]["zoom"] == pytest.approx(1.5)

    # manual dx/dy/zoom_scale compose on top of the contribution
    spec = _base_spec(override={"enabled": True, "dx": 4.0, "dy": -2.0,
                                "zoom_scale": 2.0})
    authored = _authored(cx=1.0, cy=1.0, zoom=1.25)
    r = _evalc(spec, 0, _resolver(40.0, 60.0), authored)
    # ox = (40−80)·1 = −40; cx = ox + authored + dx = −40+1+4
    assert r["params"]["cx"] == pytest.approx(-40.0 + 1.0 + 4.0)
    assert r["params"]["cy"] == pytest.approx(0.0 + 1.0 - 2.0)
    assert r["params"]["zoom"] == pytest.approx(1.25 * 2.0)


def test_eval_axes_and_strength():
    spec = _base_spec(smoothing={"axes": "x"})
    r = _evalc(spec, 0, _resolver(40.0, 10.0))
    assert r["offset"][1] == pytest.approx(0.0)
    assert r["offset"][0] != pytest.approx(0.0)
    spec = _base_spec(composition={"strength": 0.5})
    r = _evalc(spec, 0, _resolver(40.0, 60.0))
    assert r["offset"][0] == pytest.approx((40.0 - 80.0) * 0.5)


def test_eval_dead_zone_holds_micro_jitter():
    spec = _base_spec(smoothing={"dead_zone_w": 0.5,
                                 "dead_zone_h": 0.5})
    # dead zone = half comp extent each axis — a 10px move is inside
    r = _evalc(spec, 0, _resolver(90.0, 60.0))
    assert r["offset"][0] == pytest.approx(10.0)  # first frame latches
    frames = {0: _resolver(90.0, 60.0)(None, 0),
              1: _resolver(92.0, 60.0)(None, 1)}
    r = _evalc(spec, 1, _resolver(frames=frames))
    # 2px drift inside the zone → the latch holds frame 0's value
    assert r["offset"][0] == pytest.approx(10.0)


def test_eval_ema_smoothing_lags():
    spec = _base_spec(smoothing={"tau_seconds": 0.5})
    frames = {i: _resolver(40.0 + i * 10.0, 60.0)(None, i)
              for i in range(4)}
    r = _evalc(spec, 3, _resolver(frames=frames))
    # raw offset at frame 3 = (40+30)−80 = −10; EMA lags toward the
    # earlier (more negative) offsets, bounded by the raw at frame 0
    assert -40.0 < r["offset"][0] < -10.0


def test_eval_determinism_and_work_bound():
    spec = _base_spec(smoothing={"tau_seconds": 0.4})
    r1 = _evalc(spec, 8, _resolver(44.0, 61.0))
    r2 = _evalc(spec, 8, _resolver(44.0, 61.0))
    assert r1 == r2
    # bound convention (inherited from camerafollow): the window caps
    # at TRACK_EVAL_LIMIT // per_frame; work counts +1 evaluated frame
    assert r1["diagnostics"]["window"] \
        <= TC.TRACK_EVAL_LIMIT // 2
    assert r1["diagnostics"]["work"] \
        <= TC.TRACK_EVAL_LIMIT + 2
    assert r1["diagnostics"]["window"] <= TC.HISTORY_MAX_FRAMES


def test_eval_reacquire_flag():
    frames = {0: _resolver(40.0, 60.0)(None, 0),
              4: _resolver(60.0, 60.0)(None, 4)}
    spec = _base_spec(loss={"policy": "hold_last",
                            "reacquire_frames": 8})
    r = _evalc(spec, 4, _resolver(frames=frames))
    assert r["status"] == "resolved"
    assert r["flags"]["reacquiring"] is True


def test_eval_region_contributes_bounds():
    b = (30.0, 20.0, 60.0, 50.0)
    spec = _base_spec(zoom={"enabled": True, "occupancy": 0.5,
                            "padding": 0.0})
    r = _evalc(spec, 0, _resolver(45.0, 35.0, bounds=b))
    assert r["status"] == "resolved"
    assert r["flags"]["point_only"] is False
    assert r["targets"][0]["contributes_region"] is True
    assert r["zoom"] is not None and r["zoom"] > 1.0


# ── migration + governed surface ────────────────────────────────────

def test_migration_creates_table(client):
    with client.app.state.session_factory() as s:
        from sqlalchemy import inspect
        assert "tracking_camera_bindings" in set(
            inspect(s.bind).get_table_names())


def test_binding_crud_eval_undo_redo(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)

    spec = {"version": 1,
            "targets": [{"track_id": tid, "clip_id": clip["id"],
                         "weight": 1.0}]}
    _mkbind(client, pid, cam, spec=spec, timeline_id=t["id"],
            enabled=True)
    bid = _bind_id(client, pid)
    assert bid
    st = _binding(client, pid, bid)
    assert st["enabled"] is True and st["camera_id"] == cam
    assert st["spec"]["targets"][0]["track_id"] == tid
    assert st["timeline_id"] == t["id"]

    ev = _eval(client, pid, t["id"], 0)
    assert ev["binding"]["id"] == bid
    assert ev["evaluated"] is not None
    assert ev["evaluated"]["status"] in (
        "resolved", "held", "unavailable", "authored")

    # ops disable → undo → redo
    rev = _rev(client, pid, bid)
    _tcops(client, pid, bid, [{"op": "tcam.disable"}],
           expected_binding_revision=rev)
    assert _binding(client, pid, bid)["enabled"] is False

    cmds = client.get(f"/api/projects/{pid}/commands").json()
    ops_cmd = next(c for c in reversed(cmds)
                   if c["command_type"] == "trackcamera.ops")
    r = client.post(f"/api/projects/{pid}/commands/{ops_cmd['id']}/undo")
    assert r.status_code == 200, r.text
    assert _binding(client, pid, bid)["enabled"] is True
    r = client.post(
        f"/api/projects/{pid}/commands/{ops_cmd['id']}/redo")
    assert r.status_code == 200, r.text
    assert _binding(client, pid, bid)["enabled"] is False

    # update command re-enables
    _commit(client, pid, "trackcamera.update",
            {"binding_id": bid, "enabled": True,
             "expected_binding_revision": _rev(client, pid, bid)})
    assert _binding(client, pid, bid)["enabled"] is True

    # camera delete RESTRICTs while bound
    _commit(client, pid, "camera.delete",
            {"camera_id": cam}, expect=422)

    # delete the binding → camera delete succeeds (unassign first —
    # timeline assignment RESTRICTs independently of the binding)
    _commit(client, pid, "trackcamera.delete",
            {"binding_id": bid,
             "expected_binding_revision": _rev(client, pid, bid)})
    assert _bindings(client, pid) == []
    _commit(client, pid, "timeline.camera.unassign",
            {"timeline_id": t["id"]})
    _commit(client, pid, "camera.delete", {"camera_id": cam})


def test_binding_lifecycle_duplicate_delete(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)
    spec = {"version": 1, "targets": [{"track_id": tid}]}
    _mkbind(client, pid, cam, spec=spec, enabled=True)
    bid = _bind_id(client, pid)

    # one binding per camera — second create refuses
    _mkbind(client, pid, cam, spec=spec, expect=422)

    # duplicate onto a second camera — copies spec, disabled
    _mkcam(client, pid, "Cam2")
    cam2 = _cam_id(client, pid, "Cam2")
    _commit(client, pid, "trackcamera.duplicate",
            {"binding_id": bid, "camera_id": cam2})
    rows = _bindings(client, pid)
    assert len(rows) == 2
    dup = next(r for r in rows if r["camera_id"] == cam2)
    assert dup["enabled"] is False
    assert dup["spec"]["targets"][0]["track_id"] == tid
    # duplicating onto the bound camera refuses
    _commit(client, pid, "trackcamera.duplicate",
            {"binding_id": bid, "camera_id": cam}, expect=422)

    # duplicate is identity lifecycle — not undoable (same rule as
    # the camera/follow libraries); deleting it is the way back
    cmds = client.get(f"/api/projects/{pid}/commands").json()
    dup_cmd = next(c for c in reversed(cmds)
                   if c["command_type"] == "trackcamera.duplicate")
    r = client.post(f"/api/projects/{pid}/commands/{dup_cmd['id']}/undo")
    assert r.status_code == 409
    _commit(client, pid, "trackcamera.delete",
            {"binding_id": dup["id"],
             "expected_binding_revision": dup["revision"]})
    assert len(_bindings(client, pid)) == 1


def test_expected_binding_revision_stale_refusal(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)
    _mkbind(client, pid, cam, spec={"version": 1,
                                    "targets": [{"track_id": tid}]})
    bid = _bind_id(client, pid)
    rev = _rev(client, pid, bid)
    # one legitimate ops bump, then a stale pin refuses everywhere
    _tcops(client, pid, bid, [{"op": "tcam.strength", "strength": 0.8}],
           expected_binding_revision=rev)
    assert _rev(client, pid, bid) == rev + 1
    _tcops(client, pid, bid, [{"op": "tcam.disable"}],
           expected_binding_revision=rev, expect=422)
    _commit(client, pid, "trackcamera.update",
            {"binding_id": bid, "enabled": True,
             "expected_binding_revision": rev}, expect=422)
    _commit(client, pid, "trackcamera.delete",
            {"binding_id": bid, "expected_binding_revision": rev},
            expect=422)
    # bad pin type refuses
    _commit(client, pid, "trackcamera.delete",
            {"binding_id": bid, "expected_binding_revision": "1"},
            expect=422)


def test_ops_catalog_every_op_stages(client):
    """All 27 tcam.* ops: each stages through preview+commit and lands
    its field(s) on the persisted spec — the complete governed surface.
    """
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)
    _track(client, pid, asset, clip_id=clip["id"], name="b-roll")
    tid2 = _track_id(client, pid, name="b-roll")
    _mkbind(client, pid, cam, spec={"version": 1,
                                    "targets": [{"track_id": tid}]})
    bid = _bind_id(client, pid)

    def spec():
        return _binding(client, pid, bid)["spec"]

    def run(ops):
        _tcops(client, pid, bid, ops,
               expected_binding_revision=_rev(client, pid, bid))

    run([{"op": "tcam.enable"}])
    assert _binding(client, pid, bid)["enabled"] is True
    run([{"op": "tcam.disable"}])
    assert _binding(client, pid, bid)["enabled"] is False

    run([{"op": "tcam.targets",
          "targets": [{"track_id": tid, "weight": 2.0}]}])
    assert spec()["targets"][0]["weight"] == 2.0

    run([{"op": "tcam.target.add", "track_id": tid2,
          "clip_id": clip["id"], "weight": 0.5, "priority": 3,
          "required": False, "anchor": {"u": 0.25, "v": 0.75},
          "track_revision": 0}])
    t2 = next(x for x in spec()["targets"] if x["track_id"] == tid2)
    assert t2["weight"] == 0.5 and t2["required"] is False
    assert t2["priority"] == 3 and t2["anchor"] == {"u": 0.25, "v": 0.75}
    assert t2["track_revision"] == 0

    run([{"op": "tcam.target.weight", "track_id": tid2, "weight": 1.5}])
    assert next(x for x in spec()["targets"]
                if x["track_id"] == tid2)["weight"] == 1.5
    run([{"op": "tcam.target.priority", "track_id": tid2,
          "priority": 9}])
    assert next(x for x in spec()["targets"]
                if x["track_id"] == tid2)["priority"] == 9
    run([{"op": "tcam.target.required", "track_id": tid2,
          "required": True}])
    assert next(x for x in spec()["targets"]
                if x["track_id"] == tid2)["required"] is True
    run([{"op": "tcam.target.anchor", "track_id": tid2,
          "u": 0.1, "v": 0.9}])
    assert next(x for x in spec()["targets"]
                if x["track_id"] == tid2)["anchor"] \
        == {"u": 0.1, "v": 0.9}
    run([{"op": "tcam.target.repin", "track_id": tid2}])
    tdoc = _doc_of(client, pid, tid2)
    assert next(x for x in spec()["targets"]
                if x["track_id"] == tid2)["track_revision"] \
        == tdoc["revision"]
    run([{"op": "tcam.target.remove", "track_id": tid2}])
    assert [x["track_id"] for x in spec()["targets"]] == [tid]

    run([{"op": "tcam.preset", "preset": "left_third"}])
    assert spec()["composition"]["preset"] == "left_third"
    run([{"op": "tcam.anchor", "u": 0.3, "v": 0.4}])
    c = spec()["composition"]
    assert (c["anchor_u"], c["anchor_v"]) == (0.3, 0.4)
    assert c["preset"] == "custom"
    run([{"op": "tcam.offset", "u": 0.05, "y": 12.0}])
    c = spec()["composition"]
    assert c["offset_u"] == 0.05 and c["offset_y"] == 12.0
    run([{"op": "tcam.headroom", "mode": "fraction", "fraction": 0.2}])
    assert spec()["composition"]["headroom"] \
        == {"mode": "fraction", "fraction": 0.2}
    run([{"op": "tcam.leadroom", "mode": "authored", "fraction": 0.1,
          "direction": [1.0, 0.0]}])
    assert spec()["composition"]["lead_room"] \
        == {"mode": "authored", "fraction": 0.1,
            "direction": [1.0, 0.0]}
    run([{"op": "tcam.safe_margins", "x": 0.05, "y": 0.05}])
    c = spec()["composition"]
    assert c["safe_margin_x"] == 0.05 and c["safe_margin_y"] == 0.05
    run([{"op": "tcam.strength", "strength": 0.7}])
    assert spec()["composition"]["strength"] == 0.7

    run([{"op": "tcam.smooth", "tau_seconds": 0.25}])
    assert spec()["smoothing"]["tau_seconds"] == 0.25
    run([{"op": "tcam.deadzone", "w": 0.1, "h": 0.1}])
    sm = spec()["smoothing"]
    assert sm["dead_zone_w"] == 0.1 and sm["dead_zone_h"] == 0.1
    run([{"op": "tcam.damping", "damping": 0.3}])
    assert spec()["smoothing"]["damping"] == 0.3
    run([{"op": "tcam.motion", "max_speed": 400.0,
          "max_accel": 2000.0}])
    sm = spec()["smoothing"]
    assert sm["max_speed"] == 400.0 and sm["max_accel"] == 2000.0
    run([{"op": "tcam.axes", "axes": "x"}])
    assert spec()["smoothing"]["axes"] == "x"

    run([{"op": "tcam.zoom", "enabled": True, "occupancy": 0.5,
          "padding": 0.2, "min_zoom": 1.0, "max_zoom": 4.0,
          "tau_seconds": 0.3, "dead_zone": 0.05, "max_rate": 2.0,
          "max_accel": 8.0}])
    z = spec()["zoom"]
    assert z["enabled"] is True and z["occupancy"] == 0.5
    assert z["min_zoom"] == 1.0 and z["max_zoom"] == 4.0

    run([{"op": "tcam.confidence", "min": 0.4}])
    assert spec()["confidence"]["min"] == 0.4

    run([{"op": "tcam.loss", "policy": "authored",
          "reacquire_frames": 6, "min_valid_targets": 1}])
    ls = spec()["loss"]
    assert ls["policy"] == "authored" and ls["reacquire_frames"] == 6

    run([{"op": "tcam.revision_policy", "policy": "strict"}])
    assert spec()["loss"]["revision_policy"] == "strict"

    run([{"op": "tcam.window", "from_frame": 5, "to_frame": 50}])
    assert spec()["window"] == {"from_frame": 5, "to_frame": 50}

    run([{"op": "tcam.override", "enabled": True, "dx": 3.0,
          "dy": -1.0, "zoom_scale": 1.1,
          "contribution_enabled": False}])
    ov = spec()["override"]
    assert ov["enabled"] is True and ov["dx"] == 3.0
    assert ov["contribution_enabled"] is False

    run([{"op": "tcam.reset"}])
    s = spec()
    assert s["targets"] == [] and s["composition"]["preset"] == "center"
    run([{"op": "tcam.targets", "targets": [{"track_id": tid}]},
         {"op": "tcam.reset", "keep_targets": True}])
    s = spec()
    assert [x["track_id"] for x in s["targets"]] == [tid]
    assert s["smoothing"]["tau_seconds"] == 0.0  # rest reset


def test_ops_validation_failures(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)
    _mkbind(client, pid, cam, spec={"version": 1,
                                    "targets": [{"track_id": tid}]})
    bid = _bind_id(client, pid)
    rev = _rev(client, pid, bid)

    _tcops(client, pid, bid, [{"op": "tcam.nonexistent"}],
           expected_binding_revision=rev, expect=422)
    _tcops(client, pid, bid,
           [{"op": "tcam.preset", "preset": "center", "extra": 1}],
           expected_binding_revision=rev, expect=422)
    _tcops(client, pid, bid,
           [{"op": "tcam.preset", "preset": "bogus"}],
           expected_binding_revision=rev, expect=422)
    _tcops(client, pid, bid, [{"op": "tcam.loss", "policy": "nope"}],
           expected_binding_revision=rev, expect=422)
    _tcops(client, pid, bid,
           [{"op": "tcam.target.weight", "track_id": "ghost",
             "weight": 1.0}],
           expected_binding_revision=rev, expect=422)
    _tcops(client, pid, bid, [], expect=422)
    _tcops(client, pid, bid,
           [{"op": "tcam.disable"}] * 129, expect=422)  # batch bound
    _tcops(client, pid, bid, [{"op": "not-an-object"}],
           expected_binding_revision=rev, expect=422)
    # ops leaving the spec invalid refuse (lead_room authored needs dir)
    _tcops(client, pid, bid,
           [{"op": "tcam.leadroom", "mode": "authored",
             "fraction": 0.1}],
           expected_binding_revision=rev, expect=422)


def test_create_validation_failures(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)
    spec = {"version": 1, "targets": [{"track_id": tid}]}

    _mkbind(client, pid, "nonexistent-cam", spec=spec, expect=404)
    _mkbind(client, pid, cam, spec=spec,
            timeline_id="nonexistent-tl", expect=422)
    _mkbind(client, pid, cam, spec={"version": 1,
                                    "targets": [{"track_id": "ghost"}]},
            expect=422)
    _mkbind(client, pid, cam, spec={"version": 99}, expect=422)
    # unknown payload field on the command itself
    _commit(client, pid, "trackcamera.create",
            {"camera_id": cam, "bogus": 1}, expect=422)
    _commit(client, pid, "trackcamera.update",
            {"binding_id": "ghost"}, expect=404)


def test_follow_mutual_exclusion(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)

    spec = {"version": 1, "targets": [{"track_id": tid}]}
    _mkbind(client, pid, cam, spec=spec, enabled=True)
    _commit(client, pid, "camerafollow.create",
            {"camera_id": cam, "enabled": True}, expect=422)
    _commit(client, pid, "camerafollow.create",
            {"camera_id": cam, "enabled": False})
    fid = client.get(f"/api/projects/{pid}/camera-follows").json()[0]["id"]
    frev = client.get(f"/api/projects/{pid}/camera-follows").json()[0]["revision"]
    _commit(client, pid, "camerafollow.update",
            {"follow_id": fid, "enabled": True,
             "expected_follow_revision": frev}, expect=422)

    bid = _bind_id(client, pid)
    _commit(client, pid, "trackcamera.update",
            {"binding_id": bid, "enabled": False,
             "expected_binding_revision": _rev(client, pid, bid)})
    frev = client.get(f"/api/projects/{pid}/camera-follows").json()[0]["revision"]
    _commit(client, pid, "camerafollow.update",
            {"follow_id": fid, "enabled": True,
             "expected_follow_revision": frev})
    _commit(client, pid, "trackcamera.update",
            {"binding_id": bid, "enabled": True,
             "expected_binding_revision": _rev(client, pid, bid)},
            expect=422)


def test_edl_pins_track_docs(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)
    _commit(client, pid, "track.ops",
            {"track_id": tid,
             "expected_track_revision": _doc_of(client, pid, tid)["revision"],
             "operations": [{"op": "trk.enable"}]})

    spec = {"version": 1, "targets": [{"track_id": tid}]}
    _mkbind(client, pid, cam, spec=spec, timeline_id=t["id"],
            enabled=True)

    with client.app.state.session_factory() as s:
        from app.db.models import Timeline
        from app.domain import timeline as tld
        tl = s.query(Timeline).filter_by(id=t["id"]).one()
        edl = tld.edl_json_v2(s, tl)
    assert tid in (edl.get("trackcamera_tracks") or {})
    found = any(
        ((c.get("camera") or {}).get("trackcamera") or {}).get("id")
        for c in edl.get("clips") or [])
    tl_cam = (edl.get("camera_timeline") or {}).get("trackcamera") or {}
    assert found or tl_cam.get("id"), \
        "expected trackcamera serialized in camera state"


def test_eval_endpoint_status_vocabulary(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)
    spec = {"version": 1, "targets": [{"track_id": tid}]}
    _mkbind(client, pid, cam, spec=spec, timeline_id=t["id"],
            enabled=True)
    bid = _bind_id(client, pid)

    ev = _eval(client, pid, t["id"], 0)
    assert ev["binding"]["id"] == bid
    assert ev["evaluated"]["status"] in (
        "resolved", "held", "authored")

    # disabled binding → binding serializes but nothing evaluates
    _tcops(client, pid, bid, [{"op": "tcam.disable"}],
           expected_binding_revision=_rev(client, pid, bid))
    ev = _eval(client, pid, t["id"], 0)
    assert ev["binding"]["id"] == bid
    assert ev["evaluated"] is None

    # scoped to another timeline → out_of_scope on this one
    t2 = _tl(client, pid, name="Cut 2")
    _assign(client, pid, t2["id"], cam)
    _commit(client, pid, "trackcamera.update",
            {"binding_id": bid, "enabled": True,
             "timeline_id": t2["id"],
             "expected_binding_revision": _rev(client, pid, bid)})
    ev = _eval(client, pid, t["id"], 0)
    assert ev["evaluated"]["status"] == "out_of_scope"
    ev = _eval(client, pid, t2["id"], 0)
    assert ev["evaluated"]["status"] in (
        "resolved", "held", "unavailable", "authored")

    # no camera on the timeline → binding/evaluated absent
    t3 = _tl(client, pid, name="Cut 3")
    ev = _eval(client, pid, t3["id"], 0)
    assert ev["binding"] is None and ev["evaluated"] is None


def test_project_duplicate_remaps_binding(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)
    spec = {"version": 1,
            "targets": [{"track_id": tid, "clip_id": clip["id"]}]}
    _mkbind(client, pid, cam, spec=spec, timeline_id=t["id"],
            enabled=True)

    _commit(client, pid, "project.duplicate", {"name": "Copy"})
    pid2 = next(p["id"] for p in client.get("/api/projects").json()
                if p.get("name") == "Copy" and p["id"] != pid)
    rows2 = _bindings(client, pid2)
    assert len(rows2) == 1
    b2 = rows2[0]
    assert b2["id"] != _bind_id(client, pid)
    assert b2["camera_id"] == _cameras(client, pid2)[0]["id"]
    assert b2["enabled"] is True                # preserved
    assert b2["timeline_id"] != t["id"]          # remapped
    t2 = b2["spec"]["targets"][0]
    assert t2["track_id"] != tid                 # remapped
    assert t2["clip_id"] != clip["id"]           # remapped
    tls2 = client.get(f"/api/projects/{pid2}/timelines").json()
    clips2 = _detail(client, pid2, tls2[0]["id"])["clips"]
    tracks2 = client.get(f"/api/projects/{pid2}/tracks").json()
    assert t2["clip_id"] == clips2[0]["id"]
    assert t2["track_id"] == tracks2[0]["id"]
    assert b2["timeline_id"] == tls2[0]["id"]


def test_backup_v16_roundtrip(client, tmp_path):
    """Bindings ride the v16 package; track/clip refs inside the spec
    remap to the restored identities."""
    pid = make_project(client)["id"]
    payload = b"v" * 100
    sha = hashlib.sha256(payload).hexdigest()
    blob = tmp_path / "data" / "blobs" / sha[:2] / "v"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(payload)
    asset = _video(client, pid, name="bk.mp4", sha=sha)
    t = _tl(client, pid)
    _insert(client, pid, t["id"], asset)
    clip = _detail(client, pid, t["id"])["clips"][0]
    _mkcam(client, pid, "BC")
    cam = _cam_id(client, pid, "BC")
    _assign(client, pid, t["id"], cam)
    _track(client, pid, asset, clip_id=clip["id"], name="hero")
    tid = _track_id(client, pid)

    spec = {"version": 1,
            "targets": [{"track_id": tid, "clip_id": clip["id"],
                         "weight": 2.0}],
            "composition": {"preset": "left_third"},
            "smoothing": {"tau_seconds": 0.35}}
    _mkbind(client, pid, cam, spec=spec, timeline_id=t["id"],
            enabled=True)

    _commit(client, pid, "backup.export", {"kind": "backup"})
    job = client.get(f"/api/projects/{pid}/jobs").json()[-1]
    done = wait_for_job(client, pid, job["id"], timeout=120)
    assert done["status"] == "succeeded", done.get("error") or done
    pkg = Path(done["result_json"]["package_path"])
    with zipfile.ZipFile(pkg) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["format_version"] == 16
    assert len(manifest["entities"]["tracking_camera_bindings"]) == 1

    r = client.post("/api/packages/import",
                    json={"package_path": str(pkg)})
    assert r.status_code == 200, r.text
    done = wait_for_job(client, r.json()["project_id"],
                        r.json()["job_id"], timeout=120)
    assert done["status"] == "succeeded", done.get("error") or done
    pid2 = r.json()["project_id"]
    rows2 = _bindings(client, pid2)
    assert len(rows2) == 1 and rows2[0]["enabled"] is True
    sp = rows2[0]["spec"]
    assert sp["composition"]["preset"] == "left_third"
    assert sp["smoothing"]["tau_seconds"] == pytest.approx(0.35)
    t2 = sp["targets"][0]
    assert t2["track_id"] != tid                 # remapped
    assert t2["clip_id"] != clip["id"]           # remapped
    tls2 = client.get(f"/api/projects/{pid2}/timelines").json()
    clips2 = _detail(client, pid2, tls2[0]["id"])["clips"]
    tracks2 = client.get(f"/api/projects/{pid2}/tracks").json()
    assert t2["clip_id"] == clips2[0]["id"]
    assert t2["track_id"] == tracks2[0]["id"]


def test_read_endpoints_and_isolation(client):
    pid = make_project(client)["id"]
    asset, t, clip, cam, tid = _fixture(client, pid)
    _mkbind(client, pid, cam, spec={"version": 1,
                                    "targets": [{"track_id": tid}]})
    bid = _bind_id(client, pid)
    assert _binding(client, pid, bid)["id"] == bid

    r = client.get(f"/api/projects/{pid}/tracking-cameras/nonexistent")
    assert r.status_code == 404

    # cross-project isolation: the binding id doesn't resolve elsewhere
    pid2 = make_project(client, name="Other")["id"]
    r = client.get(f"/api/projects/{pid2}/tracking-cameras/{bid}")
    assert r.status_code == 404
    _commit(client, pid2, "trackcamera.update",
            {"binding_id": bid, "enabled": False}, expect=404)


def test_legacy_project_neutral(client):
    """No binding → the trackcamera block is absent/null everywhere —
    exact legacy camera behavior preserved."""
    pid = make_project(client)["id"]
    asset, t, clip, cam, _ = _fixture(client, pid, track=False)
    assert _bindings(client, pid) == []
    ev = _eval(client, pid, t["id"], 0)
    assert ev["binding"] is None and ev["evaluated"] is None
    st = _detail(client, pid, t["id"])
    cam_state = next(
        (c.get("camera") for c in st["clips"] if c.get("camera")),
        None)
    if cam_state is not None:
        assert cam_state.get("trackcamera") is None
