"""AVEP-1 — animation contracts + deterministic evaluation tests.

Pure-contract tests: no app, no database, no session. Covers the
ratified IA-R01..05 contracts — canonical parameters, affine transform,
deterministic evaluation, time domains, lifecycle continuity, canonical
serialization — plus the shared backend/frontend conformance vectors
(backend/tests/data/anim_conformance_vectors.json).
"""
import json
from fractions import Fraction
from pathlib import Path

import pytest

from app.domain import animation as A

VECTORS = json.loads(
    (Path(__file__).resolve().parent / "data"
     / "anim_conformance_vectors.json").read_text())


def _ch(param="pos_x", keys=(), **kw):
    return A.Channel(param=param, keys=tuple(keys), **kw)


# ── Parameter registry + validation ─────────────────────────────────


def test_param_registry_complete():
    assert set(A.PARAMS) == {"pos_x", "pos_y", "scale_x", "scale_y",
                             "rotation_deg", "anchor_x", "anchor_y",
                             "opacity"}
    assert A.NEUTRAL["opacity"] == 1.0
    assert A.NEUTRAL["scale_x"] == 1.0
    assert A.NEUTRAL["anchor_x"] == 0.5


def test_neutral_params_are_neutral():
    assert A.is_neutral({})
    assert A.is_neutral(A.NEUTRAL)
    assert not A.is_neutral({"pos_x": 1})


def test_validate_unknown_param():
    with pytest.raises(A.AnimError):
        A.validate_params({"bogus": 1.0})


@pytest.mark.parametrize("bad", [float("nan"), float("inf"),
                                 float("-inf")])
def test_validate_nonfinite(bad):
    with pytest.raises(A.AnimError):
        A.validate_params({"pos_x": bad})


def test_validate_bool_rejected():
    with pytest.raises(A.AnimError):
        A.validate_params({"pos_x": True})


@pytest.mark.parametrize("name,value", [
    ("opacity", 1.5), ("opacity", -0.5),
    ("anchor_x", 2.0), ("anchor_y", -0.01),
    ("scale_x", 1e5), ("scale_y", -1e5)])
def test_validate_range(name, value):
    with pytest.raises(A.AnimError):
        A.validate_params({name: value})


def test_resolved_params_defaults():
    p = A.resolved_params({"pos_x": 5})
    assert p["pos_x"] == 5.0
    assert p["scale_y"] == 1.0
    assert p["anchor_x"] == 0.5


# ── Canonical affine transform ───────────────────────────────────────


def test_neutral_matrix_is_identity():
    assert A.transform_matrix({}, 100, 50) == A.IDENTITY
    assert A.transform_matrix(A.NEUTRAL, 1920, 1080) == A.IDENTITY


def test_matrix_anchor_is_fixed_point():
    # Rotation about the anchor leaves the anchor pixel unmoved.
    m = A.transform_matrix({"rotation_deg": 90}, 100, 50)
    x, y = A.apply_matrix(m, 50, 25)
    assert x == pytest.approx(50.0)
    assert y == pytest.approx(25.0)


def test_matrix_rotation_corner():
    # 90° CW (y-down): the fitted rect's top-left corner lands at (75,-25)
    # for a 100x50 rect anchored at center.
    m = A.transform_matrix({"rotation_deg": 90}, 100, 50)
    x, y = A.apply_matrix(m, 0, 0)
    assert x == pytest.approx(75.0)
    assert y == pytest.approx(-25.0)


def test_matrix_scale_about_corner_anchor():
    m = A.transform_matrix({"scale_x": 2, "anchor_x": 0, "anchor_y": 0},
                           100, 50)
    assert A.apply_matrix(m, 0, 0) == pytest.approx((0, 0))
    assert A.apply_matrix(m, 50, 10) == pytest.approx((100, 10))


def test_matrix_compose_order():
    # Anchor rotation must be T(anchor)·R·S·T(-anchor): rotating 90°
    # about a corner anchor moves the opposite corner to (-w,+h)... but
    # about the CENTER anchor it stays inside — distinguish them.
    mc = A.transform_matrix({"rotation_deg": 180}, 100, 50)
    mk = A.transform_matrix({"rotation_deg": 180,
                             "anchor_x": 0, "anchor_y": 0}, 100, 50)
    xc, yc = A.apply_matrix(mc, 0, 0)
    # Corner anchor: the anchor pixel (0,0) is fixed; the OPPOSITE
    # corner mirrors about it. Center anchor: corner maps to its
    # opposite — proves the anchor term is applied.
    xk, yk = A.apply_matrix(mk, 0, 0)
    xo, yo = A.apply_matrix(mk, 100, 50)
    assert (xc, yc) == pytest.approx((100, 50))
    assert (xk, yk) == pytest.approx((0, 0))
    assert (xo, yo) == pytest.approx((-100, -50))


def test_opacity_not_in_matrix():
    m = A.transform_matrix({"opacity": 0.5}, 100, 50)
    assert m == A.IDENTITY


# ── Deterministic evaluation ─────────────────────────────────────────


def test_eval_hold_and_linear():
    ch = _ch(keys=[A.Keyframe(0, 1.0, "hold"), A.Keyframe(10, 3.0)])
    assert A.evaluate(ch, 5) == 1.0
    ch2 = _ch(keys=[A.Keyframe(0, 0.0), A.Keyframe(10, 2.0)])
    assert A.evaluate(ch2, 5) == pytest.approx(1.0)
    assert A.evaluate(ch2, 0) == 0.0
    assert A.evaluate(ch2, 10) == 2.0


def test_eval_ease_in_out():
    ch = _ch("scale_x", [A.Keyframe(0, 0.0, "ease_in_out"),
                         A.Keyframe(10, 1.0, "ease_in_out")])
    assert A.evaluate(ch, 5) == pytest.approx(0.5)
    assert A.evaluate(ch, 2) == pytest.approx(0.104)


def test_eval_boundaries_and_empty():
    ch = _ch(keys=[A.Keyframe(10, 7.0), A.Keyframe(20, 9.0)])
    assert A.evaluate(ch, 3) == 7.0
    assert A.evaluate(ch, 99) == 9.0
    assert A.evaluate(_ch(static_value=0.25), 4) == 0.25
    assert A.evaluate(_ch("opacity"), 4) == 1.0
    dis = _ch(static_value=0.75, enabled=False,
              keys=[A.Keyframe(0, 0.0), A.Keyframe(9, 9.0)])
    assert A.evaluate(dis, 5) == 0.75


def test_make_channel_rejects_duplicates():
    with pytest.raises(A.AnimError):
        A.make_channel("pos_x", [A.Keyframe(5, 1.0), A.Keyframe(5, 2.0)])


def test_make_channel_sorts():
    ch = A.make_channel("pos_x", [A.Keyframe(10, 9.0), A.Keyframe(0, 1.0)])
    assert [k.frame for k in ch.keys] == [0, 10]


def test_channel_bad_domain_and_param():
    with pytest.raises(A.AnimError):
        A.Channel(param="nope")
    with pytest.raises(A.AnimError):
        A.Channel(param="pos_x", time_domain="nope")


def test_eval_frame_must_be_int():
    with pytest.raises(A.AnimError):
        A.evaluate(_ch(keys=[A.Keyframe(0, 1.0)]), 1.5)


def test_evaluate_transform_merges_neutral():
    ch = _ch("scale_x", [A.Keyframe(0, 2.0)])
    out = A.evaluate_transform({"scale_x": ch}, 0)
    assert out["scale_x"] == 2.0
    assert out["pos_x"] == 0.0
    assert out["opacity"] == 1.0


# ── Time-domain mapping ──────────────────────────────────────────────

CTX = {"tl_fps": Fraction(30), "src_fps": Fraction(24000, 1001),
       "position": 500, "in_frame": 100, "tl_frames": 90}


def test_convert_clip_to_source_ntsc():
    assert A.convert_frame(30, "clip_local", "source_content",
                           **CTX) == Fraction(124100, 1001)


def test_convert_clip_to_composition_and_back():
    assert A.convert_frame(30, "clip_local", "composition", **CTX) == 530
    assert A.convert_frame(530, "composition", "clip_local", **CTX) == 30


def test_convert_clip_to_normalized():
    assert A.convert_frame(45, "clip_local", "normalized", **CTX) == \
        Fraction(1, 2)


def test_convert_source_to_clip():
    assert A.convert_frame(148, "source_content", "clip_local",
                           **CTX) == Fraction(3003, 50)


def test_convert_same_domain_identity():
    assert A.convert_frame(7, "clip_local", "clip_local", **CTX) == 7


def test_convert_bad_domain():
    with pytest.raises(A.AnimError):
        A.convert_frame(1, "clip_local", "nope", **CTX)


# ── Lifecycle continuity ─────────────────────────────────────────────


def _lin():
    return _ch(keys=[A.Keyframe(0, 0.0), A.Keyframe(10, 10.0)])


def test_trim_preserves_keys_and_continuity():
    t = A.trim_channel(_lin(), 2, 8)
    assert [k.frame for k in t.keys] == [0, 2, 8, 10]
    for f in range(2, 9):
        assert A.evaluate(t, f) == pytest.approx(float(f))


def test_trim_boundary_keys_exact():
    t = A.trim_channel(_lin(), 2, 8)
    by = {k.frame: k for k in t.keys}
    assert by[2].value == 2.0 and by[8].value == 8.0
    assert by[2].interp == "linear"


def test_trim_existing_boundary_not_duplicated():
    t = A.trim_channel(_lin(), 0, 10)
    assert [k.frame for k in t.keys] == [0, 10]


def test_split_both_sides_reproduce_original():
    left, right = A.split_channel(_lin(), 4)
    for f in range(5):
        assert A.evaluate(left, f) == pytest.approx(float(f))
    for f in range(4, 11):
        assert A.evaluate(right, f) == pytest.approx(float(f))
    assert {k.frame for k in left.keys} == {0, 4, 10}
    assert {k.frame for k in right.keys} == {0, 4, 10}


def test_split_ease_no_boundary_key():
    # IA-R03/SC-R02: a plain boundary key inside an ease_in_out segment
    # would re-parameterize the cubic — no key is inserted; continuity
    # comes from the preserved original endpoints.
    ch = _ch("scale_x", [A.Keyframe(0, 0.0, "ease_in_out"),
                         A.Keyframe(10, 1.0, "ease_in_out")])
    left, right = A.split_channel(ch, 5)
    assert [k.frame for k in left.keys] == [0, 10]
    assert [k.frame for k in right.keys] == [0, 10]
    for side in (left, right):
        assert A.evaluate(side, 5) == pytest.approx(0.5)
        assert A.evaluate(side, 7) == pytest.approx(0.784)


def test_move_is_origin_stable():
    ch = _lin()
    assert A.move_channel(ch) is ch or A.move_channel(ch) == ch


def test_duplicate_new_id():
    d = A.duplicate_channel(_lin(), new_id="chan_b")
    assert d.id == "chan_b" and d.keys == _lin().keys


# ── Canonical serialization ──────────────────────────────────────────


def test_canonical_json_sorted_and_compact():
    s = A.canonical_json({"b": 1.0, "a": [2.0, {"z": -0.0, "y": 0.5}]})
    assert s == '{"a":[2,{"y":0.5,"z":0}],"b":1}'


def test_canonical_json_rejects_nan():
    with pytest.raises(A.AnimError):
        A.canonical_json({"x": float("nan")})


def test_channel_json_roundtrip():
    ch = _ch("scale_y", [A.Keyframe(0, 1.0, "hold"),
                       A.Keyframe(8, 2.0, "linear")],
             static_value=1.5, id="c1")
    d = A.channel_to_json(ch)
    assert A.channel_from_json(d) == ch
    assert A.canonical_json(d) == A.canonical_json(
        A.channel_to_json(A.channel_from_json(d)))


# ── Shared conformance vectors ───────────────────────────────────────


def _approx_or_exact(value, expected, exact):
    if exact:
        assert value == expected
    else:
        assert value == pytest.approx(expected, abs=A.ABS_TOL,
                                    rel=A.REL_TOL)


def test_vectors_eval():
    assert len(VECTORS["eval_cases"]) >= 10
    for c in VECTORS["eval_cases"]:
        ch = A.channel_from_json(c["channel"])
        _approx_or_exact(A.evaluate(ch, c["frame"]), c["value"],
                         c.get("exact", False))


def test_vectors_matrix():
    for c in VECTORS["matrix_cases"]:
        m = A.transform_matrix(c["params"], c["fitted_w"], c["fitted_h"])
        for got, exp in zip(m, c["matrix"]):
            assert got == pytest.approx(exp, abs=A.ABS_TOL, rel=A.REL_TOL)


def test_vectors_map():
    for c in VECTORS["map_cases"]:
        ctx = {k: (Fraction(*v) if k.endswith("fps") else v)
               for k, v in c["ctx"].items()}
        got = A.convert_frame(c["n"], c["from"], c["to"], **ctx)
        assert got == Fraction(c["num"], c["den"])


def test_vectors_lifecycle():
    for c in VECTORS["lifecycle_cases"]:
        ch = A.channel_from_json(c["channel"])
        if c["op"] == "trim":
            out = A.trim_channel(ch, c.get("in"), c.get("out"))
            assert [k.frame for k in out.keys] == c["key_frames"]
            for e in c["eval"]:
                _approx_or_exact(A.evaluate(out, e["frame"]), e["value"],
                                 e.get("exact", False))
        else:
            left, right = A.split_channel(ch, c["at"])
            for side, chn in (("left", left), ("right", right)):
                spec = c[side]
                assert [k.frame for k in chn.keys] == spec["key_frames"]
                for e in spec["eval"]:
                    _approx_or_exact(A.evaluate(chn, e["frame"]),
                                     e["value"], e.get("exact", False))
