"""AVEP-4-I2 — canonical mask contracts and the deterministic
alpha evaluator.

Contracts
---------
``maskshape/v1`` — one mask's static geometry + property document
(mirrors the ``atomic-track/v1``/``spatialpath/v1`` convention):
    {"contract": "maskshape/v1", "id": str, "name": str,
     "kind": "rect"|"ellipse"|"polygon"|"bezier",
     "shape": <geometry>, "opacity": 0..1, "feather": px,
     "expansion": px (signed — + expands, − contracts),
     "inverted": bool, "op": "add"|"subtract"|"intersect",
     "animation": {"geometry": [keys], "opacity": [keys],
                   "feather": [keys], "expansion": [keys]},
     "binding": <maskbind/v1>}

``maskstack/v1`` — a clip's ordered mask set: {"contract":
"maskstack/v1", "masks": [mask docs by stack position]}.

``maskanim/v1`` — keyframe records inside a mask doc:
{"id", "frame", "interp": "hold"|"linear", "easing": name?,
"shape"|"value"} — frames are ABSOLUTE SOURCE-frame indices (the
same domain tracking observations use), so trim/split/move preserve
alignment automatically.

``maskbind/v1`` — tracking binding: {"enabled", "track_id",
"ref_frame", "ref_pos": [x,y], "ref_rect": [x,y,w,h]|null,
"offset": [x,y], "mode": "translate"|"region",
"confidence_min": 0..1, "lost_policy": "hold_last"|"use_authored"|
"refuse", "track_revision": int}.

Canonical geometry semantics
----------------------------
Coordinates live in SOURCE pixels — the clip's own media coordinate
space — never in timeline, canvas or viewport units. Pixel-center
convention: pixel (x,y) covers [x, x+1)×[y, y+1) and its coverage is
the fraction of the 4×4 subgrid whose centers fall inside the
flattened polygon (scanline fill, half-open edge [y0,y1)). Rotation
is positive counter-clockwise degrees. Negative scale is not a
shape concept — dimensions are non-negative; geometry may extend
out of frame (clipped at rasterization).

Deterministic evaluator
-----------------------
Per enabled mask at one source frame:
    geometry keyframe interpolation
    → tracking-binding transform (translate / region scale+translate)
    → flatten to polygon (rect/ellipse/bézier canonical flattening)
    → antialiased coverage (4×4 subgrid)
    → expansion/contraction (signed boundary shift, Euclidean)
    → feather (linear alpha ramp over edge distance)
    → inversion
    → opacity
    → ordered stack combination.

Expansion/feather use an EXACT signed Euclidean distance to the
coverage boundary: the EDT is computed on the binary coverage;
inside the 1-px antialiasing band the AA coverage itself supplies
subpixel edge position (s = 0.5 − coverage). Per-pixel alpha:
    a = clamp(0.5 − (s − expansion)/max(feather,1))
where s>0 outside. feather=0 keeps a 1-px ramp matching AA edge
behavior; expansion>0 moves the boundary outward.

Stack combination operates on 8-bit alpha planes with the exact
integer semantics of Pillow's channel ops (documented, deterministic):
    add/union  : A + B − ⌊A·B/255⌋              (screen)
    subtract   : ⌊A·(255−B)/255⌋               (multiply by inverse)
    intersect  : ⌊A·B/255⌋                     (multiply)
First-enabled-mask initialization: the FIRST enabled mask's alpha
always initializes the accumulated alpha A — its declared op applies
only from the second enabled mask onward (explicit first-op
accounting: a lone 'subtract'/'intersect' mask establishes its own
coverage rather than combining against an undeclared constant).
Disabled masks and empty geometry contribute nothing; an empty or
fully-disabled stack yields NO alpha plane (neutral — the render
chain stays byte-identical to the legacy unmasked path).

Tracking binding — correction authority
---------------------------------------
Observations stay authoritative for tracking (``tracking.py`` eval);
authored mask geometry stays authoritative for masks. Per-frame:
    delta = obs_position − ref_pos;  effective = delta + offset
    translate mode : geometry shifted by `effective`
    region mode    : geometry scaled by (rect_w/ref_w, rect_h/ref_h)
                     about ref_pos then translated — only when the
                     track carries rect observations
Eligibility: observation kind ∈ {observed, corrected, interpolated,
predicted}, visible, confidence ≥ confidence_min (None confidence
passes). Ineligible → lost_policy:
    hold_last    : reuse the most recent eligible transform (bounded
                   scan back over declared observations only)
    use_authored : delta = 0 (authored geometry stands)
    refuse       : MaskRefused raised — evaluation refuses closed
No observation is ever invented; no automatic re-tracking.
"""
from __future__ import annotations

import json
import math
from array import array
from typing import Any

from app.domain import tracking as T

MASK_CONTRACT = "maskshape/v1"
STACK_CONTRACT = "maskstack/v1"
ANIM_CONTRACT = "maskanim/v1"
BIND_CONTRACT = "maskbind/v1"
PERSIST_VERSION = 1

MASK_KINDS = ("rect", "ellipse", "polygon", "bezier")
STACK_OPS = ("add", "subtract", "intersect")
FILL_RULES = ("nonzero", "evenodd")
ANCHOR_MODES = ("corner", "smooth", "symmetric")
KEY_INTERPS = ("hold", "linear")
BIND_MODES = ("translate", "region")
LOST_POLICIES = ("hold_last", "use_authored", "refuse")
ELIGIBLE_KINDS = ("observed", "corrected", "interpolated",
                  "predicted")

# §16 resource ceilings (canonical units = source pixels)
MAX_MASKS_PER_CLIP = 64
MAX_ANCHORS = 256            # vertices or bézier anchors per mask
MAX_SEGMENTS = 256           # stored polygon/bézier segments
MAX_KEYS = 512               # keyframes per animated channel
MAX_BINDINGS = 1             # tracking bindings per mask
MASK_DOC_MAX_BYTES = 256 * 1024
STACK_MAX_BYTES = 2 * 1024 * 1024
MAX_OPS = 128                # governed ops per atomic batch
COORD_BOUND = 1_000_000.0
MAX_FEATHER = 4096.0
MAX_EXPAND = 4096.0
MAX_EVAL_PIXELS = 24_000_000  # per-plane eval window (DTF memory)
SS = 4                       # coverage subgrid factor
FLAT_TOL = 0.1               # bézier flatten chord tolerance (px)
FLAT_DEPTH = 16              # bézier subdivision depth ceiling
ELLIPSE_SEGMENTS = 96        # canonical ellipse→polygon flattening

_EPS = 1e-9


class MaskError(ValueError):
    """Contract-validation failure — surfaces as a 422."""


class MaskRefused(MaskError):
    """Lost-target policy `refuse` fired during evaluation — the
    render/eval call fails closed rather than inventing coverage."""


def _fail(msg: str) -> None:
    raise MaskError(msg)


def _finite(v: Any, name: str, bound: float = COORD_BOUND) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        _fail(f"{name} must be a finite number")
    f = float(v)
    if not math.isfinite(f) or abs(f) > bound:
        _fail(f"{name} must be finite and within ±{bound:g}")
    return f


def _scalar(v: Any, name: str, lo: float, hi: float) -> float:
    f = _finite(v, name, bound=hi * 4 + 1)
    if f < lo - _EPS or f > hi + _EPS:
        _fail(f"{name} must be within [{lo:g}, {hi:g}]")
    return min(hi, max(lo, f))


def _int(v: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        _fail(f"{name} must be an integer")
    if v < lo or v > hi:
        _fail(f"{name} must be within [{lo}, {hi}]")
    return v


def _str(v: Any, name: str, maxlen: int = 120) -> str:
    if not isinstance(v, str) or len(v) > maxlen:
        _fail(f"{name} must be a string of at most {maxlen} chars")
    return v


def _pos(v: Any, name: str) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        _fail(f"{name} must be [x, y]")
    return [_finite(v[0], f"{name}[0]"), _finite(v[1], f"{name}[1]")]


# ── maskshape/v1 geometry ──────────────────────────────────────────

def _handle(v: Any, name: str) -> list[float]:
    return _pos(v, name)


def validate_shape(v: Any) -> dict:
    """Validate one geometry payload → canonical shape dict.
    ``kind`` selects the payload object; stored vertices/anchors
    carry stable string ids supplied by the writer."""
    if not isinstance(v, dict):
        _fail("shape must be an object")
    kind = v.get("kind")
    if kind not in MASK_KINDS:
        _fail(f"shape.kind must be one of {MASK_KINDS}")
    if kind == "rect":
        r = v.get("rect")
        if not isinstance(r, dict):
            _fail("rect geometry requires a 'rect' object")
        return {"kind": "rect", "rect": {
            "cx": _finite(r.get("cx"), "rect.cx"),
            "cy": _finite(r.get("cy"), "rect.cy"),
            "w": _scalar(r.get("w"), "rect.w", 0.0, COORD_BOUND),
            "h": _scalar(r.get("h"), "rect.h", 0.0, COORD_BOUND),
            "rotation_deg": _scalar(
                r.get("rotation_deg", 0.0), "rect.rotation_deg",
                -36000.0, 36000.0)}}
    if kind == "ellipse":
        e = v.get("ellipse")
        if not isinstance(e, dict):
            _fail("ellipse geometry requires an 'ellipse' object")
        return {"kind": "ellipse", "ellipse": {
            "cx": _finite(e.get("cx"), "ellipse.cx"),
            "cy": _finite(e.get("cy"), "ellipse.cy"),
            "rx": _scalar(e.get("rx"), "ellipse.rx", 0.0, COORD_BOUND),
            "ry": _scalar(e.get("ry"), "ellipse.ry", 0.0, COORD_BOUND),
            "rotation_deg": _scalar(
                e.get("rotation_deg", 0.0), "ellipse.rotation_deg",
                -36000.0, 36000.0)}}
    if kind == "polygon":
        p = v.get("polygon")
        if not isinstance(p, dict):
            _fail("polygon geometry requires a 'polygon' object")
        fr = p.get("fill_rule", "nonzero")
        if fr not in FILL_RULES:
            _fail(f"polygon.fill_rule must be one of {FILL_RULES}")
        verts = p.get("vertices")
        if not isinstance(verts, list) or not 3 <= len(verts) \
                <= MAX_ANCHORS:
            _fail(f"polygon.vertices must hold 3..{MAX_ANCHORS} "
                  "entries")
        seen: set[str] = set()
        out_v = []
        for i, vx in enumerate(verts):
            if not isinstance(vx, dict):
                _fail(f"polygon.vertices[{i}] must be an object")
            vid = _str(vx.get("id"), f"polygon.vertices[{i}].id", 64)
            if vid in seen:
                _fail(f"duplicate vertex id '{vid}'")
            seen.add(vid)
            out_v.append({"id": vid,
                          "x": _finite(vx.get("x"),
                                       f"polygon.vertices[{i}].x"),
                          "y": _finite(vx.get("y"),
                                       f"polygon.vertices[{i}].y")})
        return {"kind": "polygon", "polygon": {
            "fill_rule": fr, "vertices": out_v}}
    # bezier — closed cubic path, ≥2 anchors
    b = v.get("bezier")
    if not isinstance(b, dict):
        _fail("bezier geometry requires a 'bezier' object")
    anchors = b.get("anchors")
    if not isinstance(anchors, list) or not 2 <= len(anchors) \
            <= MAX_ANCHORS:
        _fail(f"bezier.anchors must hold 2..{MAX_ANCHORS} entries")
    seen = set()
    out_a = []
    for i, a in enumerate(anchors):
        if not isinstance(a, dict):
            _fail(f"bezier.anchors[{i}] must be an object")
        aid = _str(a.get("id"), f"bezier.anchors[{i}].id", 64)
        if aid in seen:
            _fail(f"duplicate anchor id '{aid}'")
        seen.add(aid)
        mode = a.get("mode", "corner")
        if mode not in ANCHOR_MODES:
            _fail(f"bezier.anchors[{i}].mode must be one of "
                  f"{ANCHOR_MODES}")
        out_a.append({"id": aid,
                      "x": _finite(a.get("x"),
                                   f"bezier.anchors[{i}].x"),
                      "y": _finite(a.get("y"),
                                   f"bezier.anchors[{i}].y"),
                      "in": _handle(a.get("in", [a.get("x"),
                                                 a.get("y")]),
                                    f"bezier.anchors[{i}].in"),
                      "out": _handle(a.get("out", [a.get("x"),
                                                   a.get("y")]),
                                     f"bezier.anchors[{i}].out"),
                      "mode": mode})
    return {"kind": "bezier", "bezier": {"anchors": out_a}}


def canonicalize_shape(v: Any) -> dict:
    """Validate + canonicalize; handles are ABSOLUTE positions.
    'symmetric' mode mirrors the outgoing handle about the anchor;
    'smooth' snaps the outgoing handle collinear (canonical write —
    the stored doc always satisfies its declared mode)."""
    s = validate_shape(v)
    if s["kind"] != "bezier":
        return s
    anchors = s["bezier"]["anchors"]
    for a in anchors:
        if a["mode"] == "symmetric":
            a["in"] = [2 * a["x"] - a["out"][0],
                       2 * a["y"] - a["out"][1]]
        elif a["mode"] == "smooth":
            din = (a["in"][0] - a["x"], a["in"][1] - a["y"])
            dout = (a["out"][0] - a["x"], a["out"][1] - a["y"])
            li, lo = math.hypot(*din), math.hypot(*dout)
            if li > _EPS and lo > _EPS:
                # snap `in` onto the (out,anchor) axis
                ux, uy = dout[0] / lo, dout[1] / lo
                a["in"] = [a["x"] - ux * li, a["y"] - uy * li]
    return s


def translate_shape(shape: dict, dx: float, dy: float) -> dict:
    """Shift every stored coordinate — a NEW canonical doc."""
    s = json.loads(json.dumps(shape))
    if s["kind"] == "rect":
        s["rect"]["cx"] += dx
        s["rect"]["cy"] += dy
    elif s["kind"] == "ellipse":
        s["ellipse"]["cx"] += dx
        s["ellipse"]["cy"] += dy
    elif s["kind"] == "polygon":
        for vtx in s["polygon"]["vertices"]:
            vtx["x"] += dx
            vtx["y"] += dy
    else:
        for a in s["bezier"]["anchors"]:
            a["x"] += dx
            a["y"] += dy
            a["in"][0] += dx
            a["in"][1] += dy
            a["out"][0] += dx
            a["out"][1] += dy
    return s


def scale_shape(shape: dict, sx: float, sy: float,
                ox: float, oy: float) -> dict:
    """Homothety about (ox,oy) — region-derived tracking scale.
    Rotation on rect/ellipse is preserved (the shape scales in its
    own rotated frame, which is the standard rotoscope behavior)."""
    def _sc(vx: float, vy: float) -> tuple[float, float]:
        return ox + (vx - ox) * sx, oy + (vy - oy) * sy
    s = json.loads(json.dumps(shape))
    if s["kind"] == "rect":
        s["rect"]["cx"], s["rect"]["cy"] = _sc(s["rect"]["cx"],
                                              s["rect"]["cy"])
        s["rect"]["w"] *= abs(sx)
        s["rect"]["h"] *= abs(sy)
    elif s["kind"] == "ellipse":
        s["ellipse"]["cx"], s["ellipse"]["cy"] = _sc(
            s["ellipse"]["cx"], s["ellipse"]["cy"])
        s["ellipse"]["rx"] *= abs(sx)
        s["ellipse"]["ry"] *= abs(sy)
    elif s["kind"] == "polygon":
        for vtx in s["polygon"]["vertices"]:
            vtx["x"], vtx["y"] = _sc(vtx["x"], vtx["y"])
    else:
        for a in s["bezier"]["anchors"]:
            a["x"], a["y"] = _sc(a["x"], a["y"])
            a["in"] = list(_sc(a["in"][0], a["in"][1]))
            a["out"] = list(_sc(a["out"][0], a["out"][1]))
    return s


def topology_compatible(a: dict, b: dict) -> bool:
    """Linear geometry interpolation requires identical kind and
    the same ordered vertex/anchor identity set."""
    if a.get("kind") != b.get("kind"):
        return False
    k = a["kind"]
    if k == "polygon":
        va = [v["id"] for v in a["polygon"]["vertices"]]
        vb = [v["id"] for v in b["polygon"]["vertices"]]
        return (va == vb
                and a["polygon"]["fill_rule"]
                == b["polygon"]["fill_rule"])
    if k == "bezier":
        aa = [(x["id"], x["mode"]) for x in a["bezier"]["anchors"]]
        bb = [(x["id"], x["mode"]) for x in b["bezier"]["anchors"]]
        return aa == bb
    return True  # rect / ellipse interpolate field-wise


# ── flattening ─────────────────────────────────────────────────────

def _rot(x: float, y: float, deg: float) -> tuple[float, float]:
    t = math.radians(deg)
    c, s = math.cos(t), math.sin(t)
    return x * c - y * s, x * s + y * c


def flatten_shape(shape: dict) -> list[tuple[float, float]]:
    """Canonical closed-polygon point list for any shape kind —
    the sole rasterization input."""
    k = shape["kind"]
    if k == "rect":
        r = shape["rect"]
        hw, hh = r["w"] / 2.0, r["h"] / 2.0
        pts = []
        for ux, uy in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
            rx, ry = _rot(ux, uy, r["rotation_deg"])
            pts.append((r["cx"] + rx, r["cy"] + ry))
        return pts
    if k == "ellipse":
        e = shape["ellipse"]
        pts = []
        for i in range(ELLIPSE_SEGMENTS):
            t = 2.0 * math.pi * i / ELLIPSE_SEGMENTS
            ux, uy = e["rx"] * math.cos(t), e["ry"] * math.sin(t)
            rx, ry = _rot(ux, uy, e["rotation_deg"])
            pts.append((e["cx"] + rx, e["cy"] + ry))
        return pts
    if k == "polygon":
        return [(v["x"], v["y"]) for v in shape["polygon"]["vertices"]]
    # bezier — de Casteljau flatten, closed loop
    anchors = shape["bezier"]["anchors"]
    n = len(anchors)
    pts: list[tuple[float, float]] = []
    for i in range(n):
        a, b = anchors[i], anchors[(i + 1) % n]
        _flatten_cubic((a["x"], a["y"]), tuple(a["out"]),
                       tuple(b["in"]), (b["x"], b["y"]), pts, 0)
    return pts


def _flatten_cubic(p0, p1, p2, p3, out, depth) -> None:
    """Recursive midpoint subdivision until the control polygon's
    chord deviation is under FLAT_TOL — shape-preserving (the
    endpoints are exact, subdivision never moves the curve)."""
    if depth >= FLAT_DEPTH or _flat_enough(p0, p1, p2, p3):
        out.append(p0)
        return
    m01 = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
    m12 = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
    m23 = ((p2[0] + p3[0]) / 2, (p2[1] + p3[1]) / 2)
    m012 = ((m01[0] + m12[0]) / 2, (m01[1] + m12[1]) / 2)
    m123 = ((m12[0] + m23[0]) / 2, (m12[1] + m23[1]) / 2)
    m = ((m012[0] + m123[0]) / 2, (m012[1] + m123[1]) / 2)
    _flatten_cubic(p0, m01, m012, m, out, depth + 1)
    _flatten_cubic(m, m123, m23, p3, out, depth + 1)


def _flat_enough(p0, p1, p2, p3) -> bool:
    dx = p3[0] - p0[0]
    dy = p3[1] - p0[1]
    d = math.hypot(dx, dy)
    if d < _EPS:
        d = 1.0
    # distance of both control points from the chord
    e1 = abs(dy * p1[0] - dx * p1[1] + p3[0] * p0[1] - p3[1] * p0[0]) / d
    e2 = abs(dy * p2[0] - dx * p2[1] + p3[0] * p0[1] - p3[1] * p0[0]) / d
    return max(e1, e2) < FLAT_TOL


# ── coverage rasterizer (canonical scanline fill) ──────────────────

def coverage_image(pts: list[tuple[float, float]], w: int, h: int,
                   fill_rule: str = "nonzero") -> bytes:
    """W×H 'L'-domain coverage: fraction of the SS×SS subgrid cells
    per pixel whose centers lie inside the polygon.

    Scanline fill on the subgrid: edges crossing subrow j at its
    center y contribute crossings; the span between crossings is
    filled by winding rule — 'nonzero' accumulates winding delta,
    'evenodd' toggles parity. Self-intersecting polygons get the
    declared rule's deterministic result. Out-of-frame geometry is
    clipped by the grid itself."""
    out = bytearray(w * h)
    if w <= 0 or h <= 0 or len(pts) < 3:
        return bytes(out)
    n = len(pts)
    # y-buckets of edges crossing each subrow center
    buckets: list[list[tuple[float, int]]] = [[] for _ in range(h * SS)]
    ymin_y, ymax_y = h * SS, -1
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        if y0 == y1:
            continue
        lo, hi = (y0, y1) if y0 < y1 else (y1, y0)
        # subrow j has center (j+0.5)/SS; half-open edge [lo,hi)
        j0 = max(0, math.ceil(lo * SS - 0.5))
        j1 = min(h * SS - 1, math.ceil(hi * SS - 0.5) - 1)
        if j1 < j0:
            continue
        winding = 1 if y1 > y0 else -1
        inv = (x1 - x0) / (y1 - y0)
        for j in range(j0, j1 + 1):
            yc = (j + 0.5) / SS
            x = x0 + (yc - y0) * inv if y1 > y0 \
                else x1 + (yc - y1) * inv
            buckets[j].append((x, winding))
        ymin_y = min(ymin_y, j0)
        ymax_y = max(ymax_y, j1)
    if ymax_y < 0:
        return bytes(out)
    acc = [0] * w            # per-pixel covered subcell count
    sub = bytearray(w * SS)  # one subrow of inside flags
    for j in range(ymin_y, ymax_y + 1):
        xs = buckets[j]
        row = j // SS
        if not xs:
            if j % SS == SS - 1:
                _flush_cov(out, row, acc, w)
            continue
        xs.sort()
        if fill_rule == "evenodd":
            inside = False
            xprev = xs[0][0]
            for x, _wd in xs:
                if inside:
                    _fill_span(sub, xprev, x)
                inside = not inside
                xprev = x
        else:
            wind = 0
            xprev = xs[0][0]
            for x, wd in xs:
                if wind != 0:
                    _fill_span(sub, xprev, x)
                wind += wd
                xprev = x
        # accumulate this subrow into pixel cells
        for sx in range(w * SS):
            if sub[sx]:
                acc[sx // SS] += 1
                sub[sx] = 0
        if j % SS == SS - 1:
            _flush_cov(out, row, acc, w)
    # partial bottom band (h*SS already multiple of SS — always flush)
    return bytes(out)


def _fill_span(sub: bytearray, x0: float, x1: float) -> None:
    i0 = max(0, math.ceil(x0 * SS - 0.5))
    i1 = min(len(sub), math.ceil(x1 * SS - 0.5))
    if i1 > i0:
        sub[i0:i1] = b"\x01" * (i1 - i0)


def _flush_cov(out: bytearray, row: int, acc: list[int],
               w: int) -> None:
    cell = SS * SS
    base = row * w
    for px in range(w):
        c = acc[px]
        if c:
            out[base + px] = (c * 255 + cell // 2) // cell
        acc[px] = 0


# ── exact Euclidean distance transform ─────────────────────────────

def _edt_1d(f: list[float]) -> list[float]:
    """Felzenszwalb–Huttenlocher 1-D squared EDT — exact."""
    n = len(f)
    d = [0.0] * n
    v = [0] * n
    z = [0.0] * (n + 1)
    k = 0
    v[0] = 0
    z[0], z[1] = -1e30, 1e30
    for q in range(1, n):
        while True:
            p = v[k]
            s = ((f[q] + q * q) - (f[p] + p * p)) / (2 * q - 2 * p)
            if s <= z[k]:
                k -= 1
            else:
                break
        k += 1
        v[k] = q
        z[k] = s
        z[k + 1] = 1e30
    k = 0
    for q in range(n):
        while z[k + 1] < q:
            k += 1
        p = v[k]
        d[q] = (q - p) * (q - p) + f[p]
    return d


def _signed_distance(cov: bytes, w: int, h: int,
                     window: tuple[int, int, int, int]
                     ) -> tuple[array, int, int, int, int]:
    """Signed distance to the coverage edge over a cropped window.

    Returns (float32 array, wx, wy, ww, wh) — value > 0 outside,
    < 0 inside, magnitude = distance in pixels to the nearest edge
    cell. The inside distance measures to the nearest uncovered cell
    and vice versa; edge-adjacent cells therefore sit at ~0.5-1.0 px
    — the AA-coverage subpixel refinement happens in the alpha
    conversion, not here."""
    x0, y0, x1, y1 = window
    ww, wh = x1 - x0, y1 - y0
    INF = float(ww * ww + wh * wh) + 1.0
    inside = array("f", bytes(4 * ww * wh))
    outside = array("f", bytes(4 * ww * wh))
    for y in range(wh):
        base = (y0 + y) * w + x0
        for x in range(ww):
            c = cov[base + x]
            inside[y * ww + x] = 0.0 if c > 0 else INF
            outside[y * ww + x] = INF if c > 0 else 0.0

    def _dt(src: array) -> array:
        # column pass
        col = array("f", bytes(4 * ww * wh))
        fbuf = [0.0] * wh
        for x in range(ww):
            for y in range(wh):
                fbuf[y] = src[y * ww + x]
            d = _edt_1d(fbuf)
            for y in range(wh):
                col[y * ww + x] = d[y]
        # row pass
        out = array("f", bytes(4 * ww * wh))
        fbuf = [0.0] * ww
        for y in range(wh):
            for x in range(ww):
                fbuf[x] = col[y * ww + x]
            d = _edt_1d(fbuf)
            for x in range(ww):
                out[y * ww + x] = d[x]
        return out

    din = _dt(inside)      # outside cells → dist² to inside
    dout = _dt(outside)    # inside cells → dist² to outside
    s = array("f", bytes(4 * ww * wh))
    for i in range(ww * wh):
        s[i] = math.sqrt(din[i]) if inside[i] == INF \
            else -math.sqrt(dout[i])
    return s, x0, y0, ww, wh


def _eval_window(pts: list[tuple[float, float]], w: int, h: int,
                 margin: float) -> tuple[int, int, int, int]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0 = max(0, math.floor(min(xs) - margin - 1))
    y0 = max(0, math.floor(min(ys) - margin - 1))
    x1 = min(w, math.ceil(max(xs) + margin + 1))
    y1 = min(h, math.ceil(max(ys) + margin + 1))
    return x0, y0, max(x1, x0), max(y1, y0)


# ── per-frame mask evaluation ─────────────────────────────────────

def shape_center(shape: dict) -> list[float]:
    """Reference centroid of a shape (arithmetic mean of control
    points) — the binding anchor for region scale."""
    pts = flatten_shape(shape)
    if not pts:
        return [0.0, 0.0]
    return [sum(p[0] for p in pts) / len(pts),
            sum(p[1] for p in pts) / len(pts)]


def eval_keys(keys: list[dict], frame: int) -> tuple[Any, dict]:
    """Canonical keyframe evaluation — sorted by frame; before the
    first key holds it, after the last holds it; 'hold' keeps the
    left key, 'linear' lerps on the LEAVING key's interpolation
    (easing modifies the segment's t). Returns (value, meta)."""
    if not keys:
        return None, {"mode": "none"}
    ks = sorted(keys, key=lambda k: (k["frame"], k["id"]))
    if frame <= ks[0]["frame"]:
        return ks[0], {"mode": "hold", "key": ks[0]["id"]}
    if frame >= ks[-1]["frame"]:
        return ks[-1], {"mode": "hold", "key": ks[-1]["id"]}
    for i in range(len(ks) - 1):
        a, b = ks[i], ks[i + 1]
        if a["frame"] <= frame < b["frame"]:
            if a.get("interp", "hold") == "hold":
                return a, {"mode": "hold", "key": a["id"]}
            t = (frame - a["frame"]) / (b["frame"] - a["frame"])
            eased = _easing(a.get("easing"), t)
            return {"_lerp": (a, b, eased)}, {"mode": "linear",
                                              "between": [a["id"],
                                                          b["id"]]}
    return ks[-1], {"mode": "hold", "key": ks[-1]["id"]}


def _easing(name: Any, t: float) -> float:
    """maskanim reuses the canonical cubic-bezier easing table from
    ``animation.py`` (ease_in/out/in_out/anticipation/overshoot) on
    the segment parameter — identical curve semantics."""
    if not name:
        return t
    from app.domain import animation as A
    if name not in A.EASINGS:
        return t
    (x1, y1), (x2, y2) = A.EASINGS[name]
    # invert x on the cubic — Newton, bounded 8 iters
    tt = t
    for _ in range(8):
        x = _bez3(tt, x1, x2) - t
        dx = _bez3d(tt, x1, x2)
        if abs(dx) < 1e-9:
            break
        tt -= x / dx
    tt = min(1.0, max(0.0, tt))
    return _bez3(tt, y1, y2)


def _bez3(t: float, a: float, b: float) -> float:
    u = 1 - t
    return 3 * u * u * t * a + 3 * u * t * t * b + t * t * t


def _bez3d(t: float, a: float, b: float) -> float:
    u = 1 - t
    return 3 * u * u * a + 6 * u * t * (b - a) + 3 * t * t * (1 - b)


def eval_scalar_channel(keys: list[dict], frame: int,
                        base: float) -> float:
    v, _meta = eval_keys(keys, frame)
    if v is None:
        return base
    if "_lerp" in v:
        a, b, t = v["_lerp"]
        return float(a["value"]) + (float(b["value"])
                                    - float(a["value"])) * t
    return float(v["value"])


def eval_geometry(mask: dict, frame: int) -> dict:
    """The animated shape at one source frame: keyframe interpolation
    under topology compatibility; an incompatible linear pair falls
    back to HOLD (write-time validation refuses the pair — eval never
    invents a blend)."""
    keys = (mask.get("animation") or {}).get("geometry") or []
    v, _meta = eval_keys(keys, frame)
    if v is None:
        return mask["shape"]
    if "_lerp" in v:
        a, b, t = v["_lerp"]
        if not topology_compatible(a["shape"], b["shape"]):
            return a["shape"]      # deterministic hold fallback
        return lerp_shape(a["shape"], b["shape"], t)
    return v["shape"]


def lerp_shape(a: dict, b: dict, t: float) -> dict:
    """Vertex-by-vertex lerp on compatible topology (same ordered
    ids — pairing is by id)."""
    def _l(x: float, y: float) -> float:
        return x + (y - x) * t
    s = json.loads(json.dumps(a))
    k = a["kind"]
    if k == "rect":
        for f in ("cx", "cy", "w", "h", "rotation_deg"):
            s["rect"][f] = _l(a["rect"][f], b["rect"][f])
    elif k == "ellipse":
        for f in ("cx", "cy", "rx", "ry", "rotation_deg"):
            s["ellipse"][f] = _l(a["ellipse"][f], b["ellipse"][f])
    elif k == "polygon":
        vb = {v["id"]: v for v in b["polygon"]["vertices"]}
        for vtx in s["polygon"]["vertices"]:
            o = vb[vtx["id"]]
            vtx["x"] = _l(vtx["x"], o["x"])
            vtx["y"] = _l(vtx["y"], o["y"])
    else:
        vb = {x["id"]: x for x in b["bezier"]["anchors"]}
        for anc in s["bezier"]["anchors"]:
            o = vb[anc["id"]]
            for f in ("x", "y"):
                anc[f] = _l(anc[f], o[f])
            for f in ("in", "out"):
                anc[f] = [_l(anc[f][0], o[f][0]),
                          _l(anc[f][1], o[f][1])]
    return s


# ── maskbind/v1 ────────────────────────────────────────────────────

def validate_binding(v: Any) -> dict:
    if v is None:
        return {"contract": BIND_CONTRACT, "enabled": False,
                "track_id": None, "ref_frame": 0,
                "ref_pos": [0.0, 0.0], "ref_rect": None,
                "offset": [0.0, 0.0], "mode": "translate",
                "confidence_min": 0.0, "lost_policy": "hold_last",
                "track_revision": 0}
    if not isinstance(v, dict):
        _fail("binding must be an object")
    mode = v.get("mode", "translate")
    if mode not in BIND_MODES:
        _fail(f"binding.mode must be one of {BIND_MODES}")
    pol = v.get("lost_policy", "hold_last")
    if pol not in LOST_POLICIES:
        _fail(f"binding.lost_policy must be one of {LOST_POLICIES}")
    tid = v.get("track_id")
    if v.get("enabled", False) and not tid:
        _fail("enabled binding requires track_id")
    rr = v.get("ref_rect")
    return {"contract": BIND_CONTRACT,
            "enabled": bool(v.get("enabled", False)),
            "track_id": (str(tid) if tid else None),
            "ref_frame": _int(v.get("ref_frame", 0), "ref_frame",
                              0, 86_400),
            "ref_pos": _pos(v.get("ref_pos", [0, 0]), "ref_pos"),
            "ref_rect": (list(rr) if isinstance(rr, (list, tuple))
                         and len(rr) == 4 else None),
            "offset": _pos(v.get("offset", [0, 0]), "offset"),
            "mode": mode,
            "confidence_min": _scalar(v.get("confidence_min", 0.0),
                                      "confidence_min", 0.0, 1.0),
            "lost_policy": pol,
            "track_revision": _int(v.get("track_revision", 0),
                                   "track_revision", 0, 1 << 40)}


def _obs_eligible(obs: dict, confidence_min: float) -> bool:
    if obs.get("kind") not in ELIGIBLE_KINDS:
        return False
    if obs.get("visible") is False:
        return False
    conf = obs.get("confidence")
    if conf is not None and conf < confidence_min - _EPS:
        return False
    return ("point" in obs) or ("rect" in obs)


def _transform_at(obs: dict, bind: dict) -> tuple[float, float,
                                                float, float]:
    """dx, dy, sx, sy from an eligible observation."""
    geom = {}
    for k in ("point", "rect"):
        if k in obs:
            geom[k] = list(obs[k])
    pos = T.geom_position(geom)
    dx = pos[0] - bind["ref_pos"][0] + bind["offset"][0]
    dy = pos[1] - bind["ref_pos"][1] + bind["offset"][1]
    sx = sy = 1.0
    if bind["mode"] == "region" and "rect" in geom \
            and bind["ref_rect"]:
        rw, rh = bind["ref_rect"][2], bind["ref_rect"][3]
        if rw > _EPS and rh > _EPS:
            sx = geom["rect"][2] / rw
            sy = geom["rect"][3] / rh
    return dx, dy, sx, sy


def resolve_binding(bind: dict, frame: int,
                    track_doc: dict | None) -> tuple:
    """→ (dx, dy, sx, sy, status). Status carries explicit state for
    diagnostics/UI; lost policies never fabricate observations."""
    if not bind.get("enabled"):
        return 0.0, 0.0, 1.0, 1.0, {"binding": "disabled"}
    if track_doc is None:
        return _lost(bind, frame, "track-unavailable")
    obs = T.eval_observation(track_doc, frame)
    if _obs_eligible(obs, bind["confidence_min"]):
        dx, dy, sx, sy = _transform_at(obs, bind)
        return dx, dy, sx, sy, {"binding": "bound",
                                "obs_kind": obs.get("kind"),
                                "confidence": obs.get("confidence")}
    return _lost(bind, frame, obs.get("kind") or "unavailable",
                 track_doc)


def _lost(bind: dict, frame: int, why: str,
          track_doc: dict | None = None) -> tuple:
    pol = bind.get("lost_policy", "hold_last")
    if pol == "use_authored":
        return 0.0, 0.0, 1.0, 1.0, {"binding": "lost",
                                    "reason": why,
                                    "policy": "use_authored"}
    if pol == "refuse":
        raise MaskRefused(
            f"mask binding refused at frame {frame}: tracked "
            f"observation {why}")
    # hold_last — bounded scan over DECLARED observations only
    if track_doc is None:
        return 0.0, 0.0, 1.0, 1.0, {"binding": "lost",
                                    "reason": why,
                                    "policy": "hold_last",
                                    "held": False}
    best = None
    for o in track_doc.get("observations") or []:
        if (o["frame"] < frame
                and _obs_eligible(o, bind["confidence_min"])
                and (best is None or o["frame"] > best["frame"])):
            best = o
    if best is None:
        return 0.0, 0.0, 1.0, 1.0, {"binding": "lost",
                                    "reason": why,
                                    "policy": "hold_last",
                                    "held": False}
    dx, dy, sx, sy = _transform_at(best, bind)
    return dx, dy, sx, sy, {"binding": "lost", "reason": why,
                            "policy": "hold_last", "held": True,
                            "held_frame": best["frame"]}


# ── full mask/stack alpha evaluation ──────────────────────────────

def mask_alpha(mask: dict, frame: int, w: int, h: int,
               track_docs: dict | None = None
               ) -> tuple[bytes | None, dict]:
    """Evaluate one mask doc at one source frame → (W×H 'L' bytes
    or None when disabled/degenerate, status)."""
    if not mask.get("enabled", True):
        return None, {"mask": mask.get("id"), "status": "disabled"}
    geom = eval_geometry(mask, frame)
    bind = mask.get("binding") or {}
    dx, dy, sx, sy, status = resolve_binding(
        bind, frame,
        (track_docs or {}).get(bind.get("track_id"))
        if bind.get("enabled") else None)
    if dx or dy:
        geom = translate_shape(geom, dx, dy)
    if sx != 1.0 or sy != 1.0:
        ax, ay = bind.get("ref_pos") or [0.0, 0.0]
        ax += bind.get("offset", [0, 0])[0]
        ay += bind.get("offset", [0, 0])[1]
        geom = scale_shape(geom, sx, sy, ax, ay)
    pts = flatten_shape(geom)
    fr = (geom.get("polygon") or {}).get("fill_rule", "nonzero") \
        if geom["kind"] == "polygon" else "nonzero"
    cov = coverage_image(pts, w, h, fr)
    feather = eval_scalar_channel(
        (mask.get("animation") or {}).get("feather") or [],
        frame, float(mask.get("feather", 0.0)))
    expansion = eval_scalar_channel(
        (mask.get("animation") or {}).get("expansion") or [],
        frame, float(mask.get("expansion", 0.0)))
    if feather > 0 or expansion != 0.0:
        win = _eval_window(pts, w, h, feather + abs(expansion) + 2)
        a = _alpha_from_distance(cov, w, h, win, expansion, feather)
    else:
        a = cov
    a = bytearray(a)
    if mask.get("inverted"):
        a = bytearray(255 - x for x in a)
    op = eval_scalar_channel(
        (mask.get("animation") or {}).get("opacity") or [],
        frame, float(mask.get("opacity", 1.0)))
    if op < 1.0 - _EPS:
        a = bytearray((x * op + 0.5) // 1 if False else
                      int(x * op + 0.5) for x in a)
    return bytes(a), {**status, "mask": mask.get("id"),
                      "status": "evaluated", "frame": frame,
                      "feather": feather, "expansion": expansion,
                      "opacity": op,
                      "resolved_shape": geom,
                      "transform": {"dx": dx, "dy": dy,
                                    "sx": sx, "sy": sy}}


def _alpha_from_distance(cov: bytes, w: int, h: int,
                         window: tuple[int, int, int, int],
                         expansion: float, feather: float) -> bytes:
    """a = clamp(0.5 − (s−e)/w·) over the window; outside it the
    distance sign alone decides (fully in/out)."""
    s, x0, y0, ww, wh = _signed_distance(cov, w, h, window)
    width = feather if feather > 0 else 1.0
    a = bytearray(cov)
    for j in range(wh):
        row = y0 + j
        for i in range(ww):
            idx = row * w + x0 + i
            si = s[j * ww + i]
            if -1.0 < si < 1.0:
                # subpixel band — AA coverage IS the signed position
                si = 0.5 - cov[idx] / 255.0
            av = 0.5 - (si - expansion) / width
            a[idx] = 0 if av <= 0 else (255 if av >= 1
                                        else int(av * 255 + 0.5))
    return bytes(a)


def combine_alpha(a: bytes, b: bytes, op: str) -> bytes:
    """Ordered stack combination — exact integer semantics:
    add: A+B−⌊AB/255⌋ (screen); subtract: ⌊A(255−B)/255⌋;
    intersect: ⌊AB/255⌋. Equal-length 'L' planes required."""
    if len(a) != len(b):
        _fail("alpha planes must share dimensions")
    out = bytearray(len(a))
    if op == "add":
        for i in range(len(a)):
            out[i] = a[i] + b[i] - (a[i] * b[i]) // 255
    elif op == "subtract":
        for i in range(len(a)):
            out[i] = (a[i] * (255 - b[i])) // 255
    else:  # intersect
        for i in range(len(a)):
            out[i] = (a[i] * b[i]) // 255
    return bytes(out)


def stack_alpha(stack: dict, frame: int, w: int, h: int,
                track_docs: dict | None = None
                ) -> tuple[bytes | None, list[dict]]:
    """Evaluate an ordered maskstack/v1 at one source frame →
    (combined 'L' plane or None, per-mask statuses). Neutral when no
    mask is enabled — callers then keep the legacy render path."""
    masks = (stack or {}).get("masks") or []
    acc: bytes | None = None
    statuses: list[dict] = []
    for m in masks:
        if not m.get("enabled", True):
            statuses.append({"mask": m.get("id"),
                             "status": "disabled"})
            continue
        a, st = mask_alpha(m, frame, w, h, track_docs)
        statuses.append(st)
        if a is None:
            continue
        if acc is None:
            acc = a          # first-enabled-mask initialization
            continue
        acc = combine_alpha(acc, a, m.get("op") or "add")
    return acc, statuses


# ── document validation (store + payload boundary) ────────────────

def validate_key(v: Any, channel: str, mask_kind: str) -> dict:
    """One maskanim/v1 key: {id, frame, interp, easing?, shape|value}."""
    if not isinstance(v, dict):
        _fail("keyframe must be an object")
    kid = _str(v.get("id"), "key.id", 64)
    frame = _int(v.get("frame"), "key.frame", 0, 86_400)
    interp = v.get("interp", "hold")
    if interp not in KEY_INTERPS:
        _fail(f"key.interp must be one of {KEY_INTERPS}")
    easing = v.get("easing")
    if easing is not None:
        from app.domain import animation as A
        if easing not in A.EASINGS:
            _fail("key.easing must be one of "
                  + ", ".join(sorted(A.EASINGS)))
    key = {"id": kid, "frame": frame, "interp": interp,
           "origin": str(v.get("origin") or "authored")}
    if easing:
        key["easing"] = easing
    if channel == "geometry":
        key["shape"] = canonicalize_shape(v.get("shape"))
    else:
        lim = {"opacity": (0.0, 1.0), "feather": (0.0, MAX_FEATHER),
               "expansion": (-MAX_EXPAND, MAX_EXPAND)}[channel]
        key["value"] = _scalar(v.get("value"), f"key.{channel}",
                               lim[0], lim[1])
    return key


def validate_animation(v: Any) -> dict:
    if v is None:
        return {}
    if not isinstance(v, dict):
        _fail("animation must be an object")
    out: dict[str, list] = {}
    kind_hint = v.get("_kind")   # internal hint for geometry checks
    for ch in ("geometry", "opacity", "feather", "expansion"):
        keys = v.get(ch) or []
        if not isinstance(keys, list) or len(keys) > MAX_KEYS:
            _fail(f"animation.{ch} must be a list of ≤{MAX_KEYS} keys")
        ok = [validate_key(k, ch, kind_hint) for k in keys]
        ok.sort(key=lambda k: (k["frame"], k["id"]))
        dup = {(k["frame"], k["id"]) for k in ok}
        if len(dup) != len(ok):
            _fail(f"duplicate key identity in animation.{ch}")
        if ch == "geometry":
            for i in range(len(ok) - 1):
                if ok[i]["interp"] == "linear" and not \
                        topology_compatible(ok[i]["shape"],
                                            ok[i + 1]["shape"]):
                    _fail("linear geometry interpolation between "
                          "keyframes with incompatible topology "
                          "(kind/vertex/anchor identities differ)")
        if ok:
            out[ch] = ok
    return out


def validate_mask_doc(v: Any) -> dict:
    """Full maskshape/v1 member document — the persisted spec."""
    if not isinstance(v, dict):
        _fail("mask document must be an object")
    if v.get("contract") != MASK_CONTRACT:
        _fail(f"mask contract must be '{MASK_CONTRACT}'")
    doc = {"contract": MASK_CONTRACT,
           "id": _str(v.get("id"), "mask.id", 64),
           "name": _str(v.get("name", ""), "mask.name"),
           "shape": canonicalize_shape(v.get("shape")),
           "opacity": _scalar(v.get("opacity", 1.0), "opacity",
                              0.0, 1.0),
           "feather": _scalar(v.get("feather", 0.0), "feather",
                              0.0, MAX_FEATHER),
           "expansion": _scalar(v.get("expansion", 0.0), "expansion",
                                -MAX_EXPAND, MAX_EXPAND),
           "inverted": bool(v.get("inverted", False)),
           "op": v.get("op", "add"),
           "binding": validate_binding(v.get("binding"))}
    if doc["op"] not in STACK_OPS:
        _fail(f"mask op must be one of {STACK_OPS}")
    anim = dict(v.get("animation") or {})
    anim["_kind"] = doc["shape"]["kind"]
    doc["animation"] = validate_animation(anim)
    b = doc["binding"]
    if b.get("enabled") and b.get("mode") == "region" \
            and not b.get("ref_rect"):
        _fail("region-mode binding requires ref_rect geometry")
    blob = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    if len(blob.encode("utf-8")) > MASK_DOC_MAX_BYTES:
        _fail(f"mask document exceeds {MASK_DOC_MAX_BYTES} bytes")
    return doc


def validate_stack_docs(docs: list[dict]) -> list[dict]:
    if not isinstance(docs, list) or len(docs) > MAX_MASKS_PER_CLIP:
        _fail(f"mask stack must be a list of ≤{MAX_MASKS_PER_CLIP}")
    out = [validate_mask_doc(d) for d in docs]
    blob = json.dumps(out, sort_keys=True, separators=(",", ":"))
    if len(blob.encode("utf-8")) > STACK_MAX_BYTES:
        _fail(f"mask stack exceeds {STACK_MAX_BYTES} bytes")
    return out


def stack_doc(masks: list[dict]) -> dict:
    """The EDL-facing maskstack/v1 document for one clip."""
    return {"contract": STACK_CONTRACT,
            "masks": [validate_mask_doc(m) for m in masks]}
