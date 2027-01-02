"""AVEP-4-I2 — canonical masking foundation qualification.

Independent fixtures + synthetic workloads covering: the
maskshape/maskstack/maskanim/maskbind contracts, the deterministic
evaluator (coverage, distance-based feather/expansion, ordered stack
ops, source-alpha semantics), animation + topology rules, tracking
binding + lost-target policies, governed mask.* commands, undo,
persistence lifecycle, backup v15 round-trip, isolation and resource
bounds. Decoded-media render qualification lives in
test_w4i2_masking_render — ffmpeg-gated like the other media suites.
"""
from __future__ import annotations

import json

import pytest

from app.domain import mask as M
from tests.conftest import make_project
from tests.test_c4b_shot_generate import _commit, _preview
from tests.test_c5a_timeline import _detail, _insert, _tl, _video

# ── document builders ─────────────────────────────────────────────

def _shape_rect(cx=20.0, cy=15.0, w=10.0, h=10.0, rot=0.0):
    return {"kind": "rect", "rect": {"cx": cx, "cy": cy, "w": w,
                                     "h": h, "rotation_deg": rot}}


def _shape_ellipse(cx=20.0, cy=15.0, rx=8.0, ry=6.0, rot=0.0):
    return {"kind": "ellipse", "ellipse": {"cx": cx, "cy": cy,
                                           "rx": rx, "ry": ry,
                                           "rotation_deg": rot}}


def _shape_poly(pts, rule="nonzero", ids=None):
    ids = ids or [f"v{i}" for i in range(len(pts))]
    return {"kind": "polygon",
            "polygon": {"fill_rule": rule,
                        "vertices": [{"id": i, "x": x, "y": y}
                                     for i, (x, y) in zip(ids, pts)]}}


def _shape_bezier(anchors):
    return {"kind": "bezier",
            "bezier": {"anchors": anchors}}


def _anchor(i, x, y, hin=None, hout=None, mode="corner"):
    return {"id": i, "x": x, "y": y,
            "in": hin or [x, y], "out": hout or [x, y], "mode": mode}


def _mask_doc(shape=None, **kw):
    d = {"contract": "maskshape/v1", "id": kw.pop("id", "m1"),
         "name": kw.pop("name", "m"),
         "shape": shape or _shape_rect(),
         "opacity": kw.pop("opacity", 1.0),
         "feather": kw.pop("feather", 0.0),
         "expansion": kw.pop("expansion", 0.0),
         "inverted": kw.pop("inverted", False),
         "op": kw.pop("op", "add"),
         "animation": kw.pop("animation", {}),
         "binding": kw.pop("binding", None)}
    d.update(kw)
    return M.validate_mask_doc(d)


def _cov(a, x, y, w=40):
    return a[y * w + x]


# ── contract (G05) ────────────────────────────────────────────────

def test_contract_validates_doc():
    d = _mask_doc(name="hero")
    assert d["contract"] == "maskshape/v1"
    assert d["shape"]["kind"] == "rect" and d["op"] == "add"


@pytest.mark.parametrize("field,value", [
    ("contract", "maskshape/v9"),
    ("op", "xor"),
])
def test_contract_refuses_bad(field, value):
    doc = _mask_doc()
    doc[field] = value
    with pytest.raises(M.MaskError):
        M.validate_mask_doc(doc)


def test_contract_refuses_nonfinite():
    doc = _mask_doc()
    doc["shape"]["rect"]["cx"] = float("nan")
    with pytest.raises(M.MaskError):
        M.validate_mask_doc(doc)
    doc = _mask_doc()
    doc["shape"]["rect"]["cx"] = 2e6
    with pytest.raises(M.MaskError):
        M.validate_mask_doc(doc)


def test_contract_refuses_malformed():
    with pytest.raises(M.MaskError):
        M.validate_mask_doc({"contract": "maskshape/v1", "id": "m",
                             "shape": {"kind": "rect"}})
    with pytest.raises(M.MaskError):
        M.validate_mask_doc(_mask_doc(
            shape={"kind": "polygon",
                   "polygon": {"vertices": [{"id": "v1", "x": 0,
                                             "y": 0}]}}))


# ── geometry (G06/G07/G08/G09) ────────────────────────────────────

def test_rect_coverage_exact():
    a, _ = M.mask_alpha(_mask_doc(), 0, 40, 30)
    assert sum(1 for v in a if v == 255) == 100
    assert _cov(a, 15, 10) == 255 and _cov(a, 24, 19) == 255
    assert _cov(a, 14, 10) == 0 and _cov(a, 25, 10) == 0


def test_rect_rotation_coverage():
    # 10×10 rotated 45°: inscribed area > axis-aligned bbox capture
    a, _ = M.mask_alpha(_mask_doc(_shape_rect(rot=45.0)), 0, 40, 30)
    n = sum(1 for v in a if v > 0)
    # rotated square diagonal extent ~14.1 → nonzero area > 100·√2/2
    assert n > 70 and _cov(a, 20, 15) == 255
    assert _cov(a, 20, 15 - 8) == 0


def test_ellipse_coverage():
    a, _ = M.mask_alpha(_mask_doc(_shape_ellipse()), 0, 40, 30)
    # sum of fractional coverage ≈ geometric area (96-gon ≈ ellipse)
    area = sum(a) / 255.0
    expected = 3.14159 * 8 * 6   # π·rx·ry ≈ 150.8
    assert abs(area - expected) < expected * 0.03
    assert _cov(a, 20, 15) == 255 and _cov(a, 20, 15 - 7) == 0


def test_polygon_fill_rules():
    # pentagram traced tip-to-tip: the center pentagon is wound
    # twice → nonzero covers it, evenodd leaves a hole
    import math as _m
    tips = [(20.0 + 10.0 * _m.cos(_m.radians(-90 + 72 * k)),
             15.0 + 10.0 * _m.sin(_m.radians(-90 + 72 * k)))
            for k in range(5)]
    pts = [tips[i] for i in (0, 2, 4, 1, 3)]
    a1, _ = M.mask_alpha(_mask_doc(_shape_poly(pts)), 0, 40, 30)
    a2, _ = M.mask_alpha(_mask_doc(_shape_poly(pts, "evenodd")),
                         0, 40, 30)
    assert sum(1 for v in a1 if v) > 0
    # center (20,15): nonzero covers, evenodd leaves a gap
    assert _cov(a1, 20, 15) > 0
    assert _cov(a2, 20, 15) == 0


def test_polygon_refuses_bad():
    with pytest.raises(M.MaskError):
        _mask_doc(_shape_poly([(0, 0), (1, 1)]))          # <3 verts
    with pytest.raises(M.MaskError):
        _mask_doc(_shape_poly([(0, 0), (1, 0), (1, 1)],
                              ids=["a", "a", "b"]))        # dup ids
    with pytest.raises(M.MaskError):
        _mask_doc(_shape_poly([(0, 0), (1, 0), (1, 1)],
                              rule="winding"))             # bad rule


def test_bezier_circle_approximation():
    # circle approximated by 4 anchors + circular arc handles
    cx, cy, r = 20.0, 15.0, 8.0
    k = 0.5523 * r
    anchors = [
        _anchor("a", cx + r, cy, [cx + r, cy - k], [cx + r, cy + k]),
        _anchor("b", cx, cy + r, [cx + k, cy + r], [cx - k, cy + r]),
        _anchor("c", cx - r, cy, [cx - r, cy + k], [cx - r, cy - k]),
        _anchor("d", cx, cy - r, [cx - k, cy - r], [cx + k, cy - r]),
    ]
    a, _ = M.mask_alpha(_mask_doc(_shape_bezier(anchors)), 0, 40, 30)
    area = sum(a) / 255.0
    expected = 3.14159 * r * r    # ≈ 201
    assert abs(area - expected) < expected * 0.03
    assert _cov(a, 20, 15) == 255 and _cov(a, 28, 15) == 0


def test_bezier_flattening_preserves_shape():
    anchors = [_anchor("a", 10, 10, hout=[14, 6]),
               _anchor("b", 30, 10, hin=[26, 6]),
               _anchor("c", 30, 20, hin=[30, 18]),
               _anchor("d", 10, 20, hout=[10, 22])]
    pts = M.flatten_shape(_mask_doc(_shape_bezier(anchors))["shape"])
    assert len(pts) >= 8            # curved edges subdivide
    assert pts[0] == (10.0, 10.0)   # endpoints exact


def test_out_of_frame_clipping():
    # rect extends past the left edge: x∈[-6,4] — clipped, no error
    a, _ = M.mask_alpha(_mask_doc(_shape_rect(cx=-1, cy=15, w=10)),
                        0, 40, 30)
    assert _cov(a, 0, 15) == 255 and _cov(a, 4, 15) == 0


def test_degenerate_and_empty():
    # zero-size rect → no coverage, no crash
    a, st = M.mask_alpha(_mask_doc(_shape_rect(w=0, h=0)), 0, 40, 30)
    assert sum(1 for v in a if v) == 0 and st["status"] == "evaluated"
    # disabled mask → neutral None
    doc = _mask_doc()
    doc["enabled"] = False
    a, st = M.mask_alpha(doc, 0, 40, 30)
    assert a is None and st["status"] == "disabled"
    # empty stack → neutral
    a, s = M.stack_alpha({"contract": "maskstack/v1", "masks": []},
                         0, 40, 30)
    assert a is None and s == []


# ── animation + topology (G10/G11) ────────────────────────────────

def _geom_key(fid, frame, shape, interp="hold", **kw):
    k = {"id": fid, "frame": frame, "interp": interp,
         "shape": shape}
    k.update(kw)
    return k


def test_geometry_keyframe_hold_and_linear():
    a, b = _shape_rect(cx=10), _shape_rect(cx=30)
    doc = _mask_doc(animation={
        "geometry": [_geom_key("k1", 0, a),
                     _geom_key("k2", 10, b, interp="hold")]})
    # k1 holds (its OWN interp governs the leaving segment): set k1
    doc["animation"]["geometry"][0]["interp"] = "hold"
    g = M.eval_geometry(doc, 5)
    assert g["rect"]["cx"] == 10
    doc["animation"]["geometry"][0]["interp"] = "linear"
    g = M.eval_geometry(doc, 5)
    assert abs(g["rect"]["cx"] - 20.0) < 1e-6
    g = M.eval_geometry(doc, 10)
    assert g["rect"]["cx"] == 30


def test_scalar_channels():
    doc = _mask_doc(animation={
        "opacity": [{"id": "k1", "frame": 0, "value": 0.0,
                     "interp": "linear"},
                    {"id": "k2", "frame": 10, "value": 1.0,
                     "interp": "hold"}]})
    assert M.eval_scalar_channel(doc["animation"]["opacity"], 5,
                                 1.0) == pytest.approx(0.5)
    assert M.eval_scalar_channel(doc["animation"]["opacity"], 20,
                                 1.0) == 1.0


def test_topology_refuses_incompatible_linear():
    a = _shape_poly([(0, 0), (4, 0), (4, 4)])
    b = _shape_poly([(0, 0), (4, 0), (4, 4), (0, 4)])
    with pytest.raises(M.MaskError):
        _mask_doc(animation={"geometry": [
            _geom_key("k1", 0, a, interp="linear"),
            _geom_key("k2", 5, b)]})


def test_topology_hold_fallback_is_deterministic():
    # construction path can't produce the pair via ops; eval must
    # still behave: incompatible linear pair holds the left shape.
    a = _shape_rect(cx=10)
    b = _shape_poly([(0, 0), (4, 0), (4, 4)])
    doc = _mask_doc()
    doc["animation"] = {"geometry": [
        {"id": "k1", "frame": 0, "interp": "linear",
         "shape": M.canonicalize_shape(a), "origin": "authored"},
        {"id": "k2", "frame": 10, "interp": "hold",
         "shape": M.canonicalize_shape(b), "origin": "authored"}]}
    g = M.eval_geometry(doc, 5)
    assert g["kind"] == "rect" and g["rect"]["cx"] == 10


def test_manual_correction_frame_specific():
    # base at 0, corrected at 7, restored at 8 — the correction is
    # a single-frame override under hold semantics
    base = M.canonicalize_shape(_shape_rect(cx=20))
    corr = M.canonicalize_shape(_shape_rect(cx=25))
    doc = _mask_doc()
    doc["animation"] = {"geometry": [
        {"id": "a", "frame": 0, "interp": "hold", "origin": "auto",
         "shape": base},
        {"id": "c", "frame": 7, "interp": "hold", "origin": "manual",
         "shape": corr},
        {"id": "b", "frame": 8, "interp": "hold", "origin": "auto",
         "shape": base}]}
    assert M.eval_geometry(doc, 6)["rect"]["cx"] == 20
    assert M.eval_geometry(doc, 7)["rect"]["cx"] == 25
    assert M.eval_geometry(doc, 8)["rect"]["cx"] == 20


def test_vertex_identity_stable_lerp():
    a = _shape_poly([(0, 0), (8, 0), (8, 8)], ids=["p", "q", "r"])
    b = _shape_poly([(0, 0), (8, 4), (8, 8)], ids=["p", "q", "r"])
    s = M.lerp_shape(M.canonicalize_shape(a), M.canonicalize_shape(b),
                     0.5)
    vs = {v["id"]: v for v in s["polygon"]["vertices"]}
    assert vs["q"]["y"] == pytest.approx(2.0)


# ── alpha processing (G12/G13/G14/G15) ────────────────────────────

def test_feather_soft_edge():
    a0, _ = M.mask_alpha(_mask_doc(feather=0), 0, 40, 30)
    a4, _ = M.mask_alpha(_mask_doc(feather=4), 0, 40, 30)
    # zero feather: coverage is binary at the boundary
    assert _cov(a0, 15, 10) == 255 and _cov(a0, 14, 10) == 0
    # feather=4: the boundary-adjacent pixels carry partial alpha
    edge = _cov(a4, 14, 15)
    assert 0 < edge < 255
    interior = _cov(a4, 20, 15)
    assert interior == 255
    # feather widens the nonzero band
    n0 = sum(1 for v in a0 if v)
    n4 = sum(1 for v in a4 if v)
    assert n4 > n0


def test_expansion_contraction():
    # rect x∈[15,25]: grid-cell signed distance to the coverage edge
    a_e, _ = M.mask_alpha(_mask_doc(expansion=3), 0, 40, 30)
    # cell 12 (dist 3) is the half-covered boundary; 13 inside, 11 out
    assert _cov(a_e, 12, 15) == 128
    assert _cov(a_e, 13, 15) == 255
    assert _cov(a_e, 11, 15) == 0
    a_c, _ = M.mask_alpha(_mask_doc(expansion=-3), 0, 40, 30)
    # contracted by 3: edge cell removed, interior survives
    assert _cov(a_c, 20, 15) == 255
    assert _cov(a_c, 15, 15) == 0
    assert _cov(a_c, 18, 15) == 255
    # fully contracted → all transparent
    a_d, _ = M.mask_alpha(_mask_doc(expansion=-6), 0, 40, 30)
    assert sum(1 for v in a_d if v) == 0


def test_inversion_and_opacity():
    a, _ = M.mask_alpha(_mask_doc(inverted=True), 0, 40, 30)
    assert _cov(a, 20, 15) == 0 and _cov(a, 5, 5) == 255
    a, _ = M.mask_alpha(_mask_doc(opacity=0.5), 0, 40, 30)
    assert _cov(a, 20, 15) in (127, 128)


def test_stack_ops_exact():
    # overlapping rects; verify the integer formulas per op
    m1 = _mask_doc(_shape_rect(cx=20, cy=15, w=10, h=10), id="a")
    m2 = _mask_doc(_shape_rect(cx=25, cy=15, w=10, h=10), id="b")
    st = {"contract": "maskstack/v1", "masks": [m1, m2]}
    a, _ = M.stack_alpha(st, 0, 40, 30)
    # union covers [15..30)
    assert _cov(a, 29, 15) == 255 and _cov(a, 15, 15) == 255
    m2["op"] = "subtract"
    a, _ = M.stack_alpha(st, 0, 40, 30)
    # subtract removes overlap → only [15..20) remains
    assert _cov(a, 15, 15) == 255 and _cov(a, 21, 15) == 0
    m2["op"] = "intersect"
    a, _ = M.stack_alpha(st, 0, 40, 30)
    # intersection keeps only [20..25)
    assert _cov(a, 22, 15) == 255 and _cov(a, 18, 15) == 0


def test_first_mask_initialization():
    # a lone 'subtract' mask still establishes its own coverage —
    # explicit first-enabled-mask semantics, not an undeclared const
    m = _mask_doc(op="subtract")
    a, _ = M.stack_alpha({"contract": "maskstack/v1", "masks": [m]},
                         0, 40, 30)
    assert _cov(a, 20, 15) == 255
    # first-op-accounting: subtract applies from mask 2 onward
    m1 = _mask_doc(_shape_rect(cx=20, w=10), id="a")
    m2 = _mask_doc(_shape_rect(cx=20, w=10), id="b", op="subtract")
    a, _ = M.stack_alpha(
        {"contract": "maskstack/v1", "masks": [m1, m2]}, 0, 40, 30)
    assert _cov(a, 20, 15) == 0


def test_neutral_no_mask_identity():
    # no enabled mask → stack_alpha returns None (callers keep the
    # byte-identical legacy path — G15 neutral requirement)
    doc = _mask_doc()
    doc["enabled"] = False
    a, s = M.stack_alpha(
        {"contract": "maskstack/v1", "masks": [doc]}, 0, 40, 30)
    assert a is None and s[0]["status"] == "disabled"


# ── tracking binding (G16/G17/G18) ────────────────────────────────

def _track_doc(kind="point", obs=None):
    return {"schema": "atomic-track/v1", "kind": kind,
            "source": {"asset_id": "a1", "sha256": "ab" * 32,
                       "width": 40, "height": 30, "frames": 100,
                       "fps_num": 24, "fps_den": 1},
            "method": {"name": "ncc-template", "interp": "linear"},
            "observations": obs or [
                {"frame": 0, "kind": "corrected",
                 "point": [20.0, 15.0], "visible": True,
                 "confidence": None, "provenance": {"src": "manual"},
                 "correction_id": "c0"},
                {"frame": 10, "kind": "observed",
                 "point": [25.0, 15.0], "visible": True,
                 "confidence": 0.9,
                 "provenance": {"src": "auto"},
                 "correction_id": None},
            ]}


def _bound_doc(**bkw):
    b = {"enabled": True, "track_id": "t1", "ref_frame": 0,
         "ref_pos": [20.0, 15.0], "ref_rect": None,
         "offset": [0.0, 0.0], "mode": "translate",
         "confidence_min": 0.0, "lost_policy": "hold_last",
         "track_revision": 1}
    b.update(bkw)
    return _mask_doc(binding=b)


def test_binding_translate():
    td = _track_doc()
    doc = _bound_doc()
    a0, st0 = M.mask_alpha(doc, 0, 40, 30, {"t1": td})
    a10, _st10 = M.mask_alpha(doc, 10, 40, 30, {"t1": td})
    assert st0["binding"] == "bound"
    # tracked +5 in x → rect spans [20,30]: 25 in, 19 out
    assert _cov(a10, 25, 15) == 255 and _cov(a10, 19, 15) == 0
    assert _cov(a0, 20, 15) == 255


def test_binding_region_scale():
    td = _track_doc("rect", obs=[
        {"frame": 0, "kind": "corrected", "rect": [16.0, 11.0, 8.0,
                                                  8.0],
         "visible": True, "confidence": None,
         "provenance": {"src": "manual"}, "correction_id": "c0"},
        {"frame": 10, "kind": "observed",
         "rect": [20.0, 11.0, 16.0, 16.0],
         "visible": True, "confidence": 0.9,
         "provenance": {"src": "auto"}, "correction_id": None}])
    doc = _bound_doc(mode="region", ref_rect=[16.0, 11.0, 8.0, 8.0])
    a, st = M.mask_alpha(doc, 10, 40, 30, {"t1": td})
    assert st["binding"] == "bound"
    # translate (+8,+4) then scale ×2 about ref_pos (20,15):
    # rect center → (36,23), spans [26,46]×[13,33], clipped to
    # the 40×30 frame → 14×17 = 238 full cells
    n = sum(1 for v in a if v == 255)
    assert n == 14 * 17
    assert _cov(a, 36, 23) == 255 and _cov(a, 20, 15) == 0


def test_binding_confidence_gate():
    td = _track_doc()
    td["observations"][1]["confidence"] = 0.2
    doc = _bound_doc(confidence_min=0.5, lost_policy="use_authored")
    a, st = M.mask_alpha(doc, 10, 40, 30, {"t1": td})
    assert st["binding"] == "lost" and st["policy"] == "use_authored"
    assert _cov(a, 20, 15) == 255   # authored geometry stands


def test_lost_hold_last():
    td = _track_doc()
    td["observations"].append(
        {"frame": 20, "kind": "lost", "visible": False,
         "confidence": None, "provenance": {"src": "auto"},
         "correction_id": None})
    doc = _bound_doc()
    a, st = M.mask_alpha(doc, 20, 40, 30, {"t1": td})
    assert st["binding"] == "lost" and st["held"] is True
    assert st["held_frame"] == 10
    assert _cov(a, 25, 15) == 255   # held the +5 transform


def test_lost_refuse_raises():
    td = _track_doc()
    td["observations"] = [
        {"frame": 20, "kind": "lost", "visible": False,
         "confidence": None, "provenance": {"src": "auto"},
         "correction_id": None}]
    doc = _bound_doc(lost_policy="refuse")
    with pytest.raises(M.MaskRefused):
        M.mask_alpha(doc, 20, 40, 30, {"t1": td})


def test_binding_no_invented_observations():
    td = _track_doc()
    td["observations"] = []
    doc = _bound_doc(lost_policy="hold_last")
    a, st = M.mask_alpha(doc, 5, 40, 30, {"t1": td})
    assert st["held"] is False and st["binding"] == "lost"
    assert _cov(a, 20, 15) == 255


# ── resource bounds (G31) ─────────────────────────────────────────

def test_resource_caps():
    with pytest.raises(M.MaskError):
        M.validate_stack_docs([_mask_doc(id=f"m{i}")
                               for i in range(65)])
    with pytest.raises(M.MaskError):
        _mask_doc(feather=5000.0)
    with pytest.raises(M.MaskError):
        _mask_doc(expansion=-5000.0)
    keys = [{"id": f"k{i}", "frame": i, "interp": "hold",
             "value": 0.0} for i in range(513)]
    with pytest.raises(M.MaskError):
        M.validate_animation({"opacity": keys})


# ── governed persistence (G19–G22) ────────────────────────────────

def _mk_clip(client, pid, name="clip.mp4"):
    t = _tl(client, pid)
    v = _video(client, pid, name=name)
    _insert(client, pid, t["id"], v)
    return _detail(client, pid, t["id"])["clips"][0]


def _mk_clip_with_blob(client, pid, tmp_path):
    """Clip whose asset has REAL bytes on disk — export packs ready
    AssetFiles by streaming bytes that hash to the row's sha."""
    import hashlib
    payload = b"v" * 100   # _video hardcodes byte_size=100
    sha = hashlib.sha256(payload).hexdigest()
    t = _tl(client, pid)
    v = _video(client, pid, sha=sha)
    _insert(client, pid, t["id"], v)
    blob = tmp_path / "data" / "blobs" / sha[:2] / "v"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(payload)
    return _detail(client, pid, t["id"])["clips"][0]


def _mk_mask(client, pid, clip_id, shape=None, **kw):
    payload = {"clip_id": clip_id,
               "shape": shape or _shape_rect(), **kw}
    _preview(client, pid, "mask.create", payload)
    _commit(client, pid, "mask.create", payload)
    stack = client.get(
        f"/api/projects/{pid}/clips/{clip_id}/masks").json()
    return stack["masks"][-1]


def test_mask_create_preview_commit(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    prev = _preview(client, pid, "mask.create",
                    {"clip_id": clip["id"], "shape": _shape_rect()})
    assert prev["resolved_mask"]["clip_id"] == clip["id"]
    _commit(client, pid, "mask.create",
            {"clip_id": clip["id"], "shape": _shape_rect(),
             "name": "hero"})
    stack = client.get(
        f"/api/projects/{pid}/clips/{clip['id']}/masks").json()
    assert len(stack["masks"]) == 1
    assert stack["masks"][0]["doc"]["shape"]["kind"] == "rect"
    assert stack["masks"][0]["name"] == "hero"


def test_mask_create_validation(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    _commit(client, pid, "mask.create",
            {"clip_id": clip["id"]}, expect=422)
    _commit(client, pid, "mask.create",
            {"clip_id": "nope", "shape": _shape_rect()}, expect=422)
    _commit(client, pid, "mask.create",
            {"clip_id": clip["id"],
             "shape": {"kind": "rect",
                       "rect": {"cx": "x", "cy": 0, "w": 1, "h": 1,
                                "rotation_deg": 0}}},
            expect=422)


def test_mask_update_stale_refusal(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.update",
            {"mask_id": m["id"], "feather": 2.0,
             "expected_mask_revision": 999}, expect=422)
    _commit(client, pid, "mask.update",
            {"mask_id": m["id"], "feather": 2.0,
             "expected_mask_revision": m["revision"]})
    state = client.get(
        f"/api/projects/{pid}/masks/{m['id']}").json()
    assert state["revision"] == m["revision"] + 1
    assert state["doc"]["feather"] == 2.0


def test_mask_duplicate_and_delete(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.duplicate", {"mask_id": m["id"]})
    stack = client.get(
        f"/api/projects/{pid}/clips/{clip['id']}/masks").json()
    assert len(stack["masks"]) == 2
    dup = stack["masks"][-1]
    assert dup["id"] != m["id"]
    _commit(client, pid, "mask.delete",
            {"mask_id": dup["id"],
             "expected_mask_revision": dup["revision"]})
    stack = client.get(
        f"/api/projects/{pid}/clips/{clip['id']}/masks").json()
    assert len(stack["masks"]) == 1


def test_mask_reorder(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m1 = _mk_mask(client, pid, clip["id"])
    m2 = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.reorder",
            {"clip_id": clip["id"], "mask_ids": [m2["id"], m1["id"]]})
    stack = client.get(
        f"/api/projects/{pid}/clips/{clip['id']}/masks").json()
    assert [x["id"] for x in stack["masks"]] == [m2["id"], m1["id"]]
    _commit(client, pid, "mask.reorder",
            {"clip_id": clip["id"], "mask_ids": [m1["id"]]},
            expect=422)


def test_mask_ops_batch(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    ops = [{"op": "props.set", "feather": 2.0},
           {"op": "key.add", "channel": "opacity", "frame": 5,
            "id": "opk1", "value": 0.5, "interp": "linear"},
           {"op": "geometry.set",
            "shape": _shape_ellipse()}]
    prev = _preview(client, pid, "mask.ops",
                    {"mask_id": m["id"], "operations": ops})
    assert len(prev["resolved_mask"]["operations"]) == 3
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"], "operations": ops})
    state = client.get(f"/api/projects/{pid}/masks/{m['id']}").json()
    assert state["doc"]["feather"] == 2.0
    assert state["doc"]["shape"]["kind"] == "ellipse"
    assert state["doc"]["animation"]["opacity"][0]["frame"] == 5


def test_mask_ops_atomic_rollback(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "props.set", "feather": 9.0},
                            {"op": "key.delete", "channel": "opacity",
                             "key_id": "nonexistent"}]},
            expect=422)
    state = client.get(f"/api/projects/{pid}/masks/{m['id']}").json()
    assert state["doc"]["feather"] == 0.0   # whole batch rolled back


def test_mask_idempotent_commit(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    p = {"clip_id": clip["id"], "shape": _shape_rect()}
    _commit(client, pid, "mask.create", p, key="mask-idem-1")
    stack = client.get(
        f"/api/projects/{pid}/clips/{clip['id']}/masks").json()
    assert len(stack["masks"]) == 1


def test_mask_ops_manual_correction(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "correct", "frame": 12,
                             "shape": _shape_rect(cx=26)}]})
    state = client.get(f"/api/projects/{pid}/masks/{m['id']}").json()
    keys = state["doc"]["animation"]["geometry"]
    assert keys[0]["frame"] == 12 and keys[0]["origin"] == "manual"


# ── undo (G23) ────────────────────────────────────────────────────

def _undo_last(client, pid, ctype):
    cmds = client.get(f"/api/projects/{pid}/commands").json()
    last = [c for c in cmds if c["command_type"] == ctype][-1]
    r = client.post(
        f"/api/projects/{pid}/commands/{last['id']}/undo")
    assert r.status_code == 200, r.text
    return r.json()


def test_mask_undo_update(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.update",
            {"mask_id": m["id"], "feather": 7.0})
    _undo_last(client, pid, "mask.update")
    state = client.get(f"/api/projects/{pid}/masks/{m['id']}").json()
    assert state["doc"]["feather"] == 0.0


def test_mask_undo_ops(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "props.set", "feather": 9.0}]})
    _undo_last(client, pid, "mask.ops")
    state = client.get(f"/api/projects/{pid}/masks/{m['id']}").json()
    assert state["doc"]["feather"] == 0.0


def test_mask_undo_reorder(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m1 = _mk_mask(client, pid, clip["id"])
    m2 = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.reorder",
            {"clip_id": clip["id"], "mask_ids": [m2["id"], m1["id"]]})
    _undo_last(client, pid, "mask.reorder")
    stack = client.get(
        f"/api/projects/{pid}/clips/{clip['id']}/masks").json()
    assert [x["id"] for x in stack["masks"]] == [m1["id"], m2["id"]]


# ── redo (G23 — canonical entity-command redo for mask ops) ───────

def _redo(client, pid, cid):
    r = client.post(f"/api/projects/{pid}/commands/{cid}/redo")
    return r


def _last_cmd(client, pid, ctype):
    cmds = client.get(f"/api/projects/{pid}/commands").json()
    return [c for c in cmds if c["command_type"] == ctype][-1]


def test_mask_redo_update_roundtrip(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.update",
            {"mask_id": m["id"], "feather": 7.0})
    c = _last_cmd(client, pid, "mask.update")
    client.post(f"/api/projects/{pid}/commands/{c['id']}/undo")
    state = client.get(f"/api/projects/{pid}/masks/{m['id']}").json()
    assert state["doc"]["feather"] == 0.0
    r = _redo(client, pid, c["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "committed"
    state = client.get(f"/api/projects/{pid}/masks/{m['id']}").json()
    assert state["doc"]["feather"] == 7.0
    # a second undo of the re-committed command also works
    client.post(f"/api/projects/{pid}/commands/{c['id']}/undo")
    state = client.get(f"/api/projects/{pid}/masks/{m['id']}").json()
    assert state["doc"]["feather"] == 0.0


def test_mask_redo_ops_and_reorder(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m1 = _mk_mask(client, pid, clip["id"])
    m2 = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.ops",
            {"mask_id": m1["id"],
             "operations": [{"op": "props.set", "opacity": 0.5}]})
    c1 = _last_cmd(client, pid, "mask.ops")
    _commit(client, pid, "mask.reorder",
            {"clip_id": clip["id"], "mask_ids": [m2["id"], m1["id"]]})
    c2 = _last_cmd(client, pid, "mask.reorder")
    client.post(f"/api/projects/{pid}/commands/{c1['id']}/undo")
    client.post(f"/api/projects/{pid}/commands/{c2['id']}/undo")
    assert _redo(client, pid, c2["id"]).status_code == 200
    stack = client.get(
        f"/api/projects/{pid}/clips/{clip['id']}/masks").json()
    assert [x["id"] for x in stack["masks"]] == [m2["id"], m1["id"]]
    assert _redo(client, pid, c1["id"]).status_code == 200
    state = client.get(f"/api/projects/{pid}/masks/{m1['id']}").json()
    assert state["doc"]["opacity"] == 0.5


def test_mask_redo_refusals(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.update",
            {"mask_id": m["id"], "feather": 3.0})
    c = _last_cmd(client, pid, "mask.update")
    # not undone -> cannot redo
    assert _redo(client, pid, c["id"]).status_code == 409
    client.post(f"/api/projects/{pid}/commands/{c['id']}/undo")
    assert _redo(client, pid, c["id"]).status_code == 200
    # a non-mask committed command has no canonical redo
    _commit(client, pid, "project.rename", {"name": "renamed"})
    rc = _last_cmd(client, pid, "project.rename")
    client.post(f"/api/projects/{pid}/commands/{rc['id']}/undo")
    r = _redo(client, pid, rc["id"])
    assert r.status_code == 409
    assert "no canonical redo" in r.json()["detail"]


# ── lifecycle + persistence (G19/G20/G21) ─────────────────────────

def _tl_id(client, pid):
    return client.get(f"/api/projects/{pid}/timelines").json()[0]["id"]


def test_clip_delete_cascades_masks(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "timeline.clip.remove",
            {"timeline_id": _tl_id(client, pid),
             "clip_id": clip["id"]})
    r = client.get(f"/api/projects/{pid}/masks/{m['id']}")
    assert r.status_code == 404


def test_project_duplicate_remaps_masks(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "project.duplicate", {"name": "dup"})
    projs = client.get("/api/projects").json()
    dup = next(p for p in projs if p["name"] == "dup")
    tls = client.get(f"/api/projects/{dup['id']}/timelines").json()
    d = client.get(
        f"/api/projects/{dup['id']}/timelines/{tls[0]['id']}").json()
    dclip = d["clips"][0]
    stack = client.get(
        f"/api/projects/{dup['id']}/clips/{dclip['id']}/masks").json()
    assert len(stack["masks"]) == 1
    assert stack["masks"][0]["id"] != m["id"]     # fresh identity
    assert stack["masks"][0]["doc"]["shape"]["rect"]["cx"] == 20.0


def _export_pkg(client, pid, tmp_path):
    from pathlib import Path

    from tests.conftest import wait_for_job
    r = _commit(client, pid, "backup.export", {"kind": "backup"})
    job = wait_for_job(client, pid, r["job_id"])
    assert job["status"] == "succeeded", job.get("error") or job
    return Path(job["result_json"]["package_path"])


def _import_pkg(client, pkg):
    from tests.conftest import wait_for_job
    r = client.post("/api/packages/import",
                    json={"package_path": str(pkg)})
    assert r.status_code == 200, r.text
    job = wait_for_job(client, r.json()["project_id"], r.json()["job_id"])
    assert job["status"] == "succeeded", job.get("error") or job
    return job["result_json"]["project_id"]


def test_backup_v15_roundtrip(client, tmp_path):
    import zipfile
    pid = make_project(client)["id"]
    clip = _mk_clip_with_blob(client, pid, tmp_path)
    _mk_mask(client, pid, clip["id"],
             shape=_shape_poly([(1, 1), (12, 1), (12, 8)]))
    pkg = _export_pkg(client, pid, tmp_path)
    with zipfile.ZipFile(pkg) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["format_version"] == 17
    assert len(manifest["entities"]["mask_masks"]) == 1
    new_pid = _import_pkg(client, pkg)
    tls = client.get(f"/api/projects/{new_pid}/timelines").json()
    d = client.get(
        f"/api/projects/{new_pid}/timelines/{tls[0]['id']}").json()
    stack = client.get(
        f"/api/projects/{new_pid}/clips/{d['clips'][0]['id']}/masks"
        ).json()
    assert len(stack["masks"]) == 1
    assert stack["masks"][0]["doc"]["shape"]["kind"] == "polygon"


def test_v14_package_restores_empty(client, tmp_path):
    # A v14 manifest (maskless) still imports — masks restore empty
    import zipfile
    pid = make_project(client)["id"]
    _mk_clip_with_blob(client, pid, tmp_path)
    pkg = _export_pkg(client, pid, tmp_path)
    old = tmp_path / "v14.atomicpkg"
    with zipfile.ZipFile(pkg) as zin:
        manifest = json.loads(zin.read("manifest.json"))
        manifest["format_version"] = 14
        manifest["entities"].pop("mask_masks", None)
        with zipfile.ZipFile(old, "w", zipfile.ZIP_DEFLATED) as zout:
            zout.writestr("manifest.json", json.dumps(manifest))
            for n in zin.namelist():
                if n.startswith("files/"):
                    zout.writestr(n, zin.read(n))
    new_pid = _import_pkg(client, old)
    tls = client.get(f"/api/projects/{new_pid}/timelines").json()
    d = client.get(
        f"/api/projects/{new_pid}/timelines/{tls[0]['id']}").json()
    stack = client.get(
        f"/api/projects/{new_pid}/clips/{d['clips'][0]['id']}/masks"
        ).json()
    assert stack["masks"] == []


def test_older_reader_refuses_v15(client, tmp_path):
    # the version gate is inside read_manifest on a real package —
    # craft one carrying a beyond-supported version header
    import zipfile

    from app.domain import backup
    pkg = tmp_path / "future.atomicpkg"
    with zipfile.ZipFile(pkg, "w") as z:
        z.writestr("manifest.json", json.dumps(
            {"format_version": backup.FORMAT_VERSION + 1,
             "project": {}}))
    with pytest.raises(backup.PackageError):
        backup.read_manifest(pkg)


# ── EDL + tracking integration ────────────────────────────────────

def _edl(client, pid):
    tid = _tl_id(client, pid)
    r = client.get(
        f"/api/projects/{pid}/timelines/{tid}/edl?version=2")
    assert r.status_code == 200, r.text
    return r.json()


def test_edl_carries_stack(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    edl = _edl(client, pid)
    ce = next(c for c in edl["clips"] if c["clip_id"] == clip["id"])
    assert ce["masks"]["masks"][0]["id"] == m["id"]


def test_edl_pins_bound_track_docs(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    # governed track on the same source
    _commit(client, pid, "track.create",
            {"kind": "point",
             "source_asset_id": clip["source_asset_id"],
             "clip_id": clip["id"],
             "anchor": {"frame": 0, "point": [20, 15]}})
    tracks = client.get(f"/api/projects/{pid}/tracks").json()
    tid_track = tracks[0]["id"]
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": tid_track}]})
    edl = _edl(client, pid)
    assert edl["mask_tracks"][tid_track]["kind"] == "point"
    assert edl["mask_tracks"][tid_track]["observations"]


def test_binding_refuses_cross_project_track(client):
    pid = make_project(client)["id"]
    other = make_project(client, "Other")["id"]
    clip = _mk_clip(client, pid)
    oclip = _mk_clip(client, other, name="other.mp4")
    _commit(client, other, "track.create",
            {"kind": "point",
             "source_asset_id": oclip["source_asset_id"],
             "anchor": {"frame": 0, "point": [5, 5]}})
    ot = client.get(f"/api/projects/{other}/tracks").json()
    otid = ot[0]["id"]
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": otid}]},
            expect=422)


def test_binding_refuses_wrong_source(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    v2 = _video(client, pid, name="other.mp4")
    _commit(client, pid, "track.create",
            {"kind": "point", "source_asset_id": v2["id"],
             "anchor": {"frame": 0, "point": [5, 5]}})
    t = client.get(f"/api/projects/{pid}/tracks").json()[0]
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": t["id"]}]},
            expect=422)


def test_binding_stale_revision_refusal(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    _commit(client, pid, "track.create",
            {"kind": "point",
             "source_asset_id": clip["source_asset_id"],
             "clip_id": clip["id"],
             "anchor": {"frame": 0, "point": [10, 10]}})
    t = client.get(f"/api/projects/{pid}/tracks").json()[0]
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": t["id"],
                             "expected_track_revision": 99}]},
            expect=422)


def test_region_bind_requires_rect_track(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    _commit(client, pid, "track.create",
            {"kind": "point",
             "source_asset_id": clip["source_asset_id"],
             "anchor": {"frame": 0, "point": [10, 10]}})
    t = client.get(f"/api/projects/{pid}/tracks").json()[0]
    m = _mk_mask(client, pid, clip["id"])
    _commit(client, pid, "mask.ops",
            {"mask_id": m["id"],
             "operations": [{"op": "bind", "track_id": t["id"],
                             "mode": "region"}]},
            expect=422)


# ── eval endpoint ─────────────────────────────────────────────────

def test_eval_endpoint(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    m = _mk_mask(client, pid, clip["id"])
    r = client.get(
        f"/api/projects/{pid}/masks/{m['id']}/eval?frame=0")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["available"] and j["alpha_stats"]["covered_px"] > 0
    r = client.get(
        f"/api/projects/{pid}/masks/{m['id']}/eval?frame=0")
    _commit(client, pid, "mask.update",
            {"mask_id": m["id"], "enabled": False})
    r = client.get(
        f"/api/projects/{pid}/masks/{m['id']}/eval?frame=0")
    assert r.json()["status"]["status"] == "disabled"


def test_mask_create_refuses_over_cap(client):
    pid = make_project(client)["id"]
    clip = _mk_clip(client, pid)
    # cheap cap check — store refuses beyond MAX_MASKS_PER_CLIP
    from app.domain import mask as _M
    from app.domain import mask_store as ms
    with client.app.state.session_factory() as s:
        clip_id = clip["id"]
        for i in range(_M.MAX_MASKS_PER_CLIP):
            ms.create_mask(s, pid, clip_id=clip_id,
                           shape=_shape_rect(cx=i % 30 + 5))
        s.commit()
    _commit(client, pid, "mask.create",
            {"clip_id": clip["id"], "shape": _shape_rect()},
            expect=422)
