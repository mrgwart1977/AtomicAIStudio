/** AVEP-2-I2 — pure graph model for the professional curve editor.
 *
 * Display space is clip-local frames (the same ruler the lanes show);
 * each visible channel's VALUES stay in their own canonical units —
 * the graph stacks one sub-lane per unit family so incompatible units
 * never share an axis (explicit compatible-unit grouping).
 *
 * Curve sampling reuses the canonical evaluator's OWN resolved tangent
 * geometry — bezier segments are drawn as the parametric cubic
 * (Bx(s), By(s)) resolved by resolveTangent, hold discontinuities are
 * real step edges, linear/ease evaluate the canonical formula. Nothing
 * here re-implements interpolation; every sample is an evaluation of
 * the same math the qualified evaluator runs at integer frames.
 * Component-free so geometry, coordinate conversion, fit ranges and
 * handle↔tangent conversion stay unit-testable. */

import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { keyDisplayFrame } from "./animBridge";
import {
  bezierYExtrema, curveSide, resolveTangent, EASINGS, INTERP_MODES,
  PARAMS, type InterpMode, type Keyframe, type TangentSide,
} from "./animEval";

/* ── unit families — compatible-unit axis grouping ───────────────── */

export interface UnitGroup {
  id: "px" | "scale" | "deg" | "norm";
  label: string;
  unit: string;
  params: string[];
}
export const UNIT_GROUPS: readonly UnitGroup[] = [
  { id: "px", label: "Position", unit: "px",
    params: ["pos_x", "pos_y"] },
  { id: "scale", label: "Scale", unit: "×",
    params: ["scale_x", "scale_y"] },
  { id: "deg", label: "Rotation", unit: "°",
    params: ["rotation_deg"] },
  { id: "norm", label: "Normalized", unit: "0–1",
    params: ["anchor_x", "anchor_y", "opacity"] },
];
export const groupOfParam = (param: string): UnitGroup | null =>
  UNIT_GROUPS.find((g) => g.params.includes(param)) ?? null;

/** Presentation format for a param value on axes/readouts (authoritative
 * values stay canonical — opacity reads as %, scale as ×, deg as °). */
export const unitOfParam = (param: string): string => {
  if (param === "opacity") return "%";
  return groupOfParam(param)?.unit ?? "";
};
export const fmtValue = (param: string, v: number): string => {
  const shown = param === "opacity" ? v * 100 : v;
  const s = Math.abs(shown) >= 100 ? shown.toFixed(1) : shown.toFixed(3);
  return s.replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "");
};

/* ── canonical curve sampling (channel-domain geometry) ──────────── */

export interface CurvePt { f: number; v: number }

const rowKeys = (ch: AnimChannelRow): Keyframe[] =>
  ch.keys.map((k) => ({
    frame: k.frame, value: k.value,
    interp: k.interp as InterpMode,
    curve: (k.curve ?? undefined) as Keyframe["curve"],
  }));

/** One segment keys[i]→keys[i+1] as channel-domain polylines. A LIST is
 * returned because hold produces a genuine discontinuity: the flat run
 * and the vertical step edge are separate polylines — callers draw the
 * step explicitly and never substitute a smooth connecting line.
 * `sub` is the sampling density per segment (clamped ≥2). */
export function segmentPolylines(
  keys: readonly Keyframe[], i: number, sub: number,
): CurvePt[][] {
  const lo = keys[i], hi = keys[i + 1];
  const span = hi.frame - lo.frame;
  const n = Math.max(2, Math.floor(sub));
  switch (lo.interp) {
    case "hold":
      return [
        [{ f: lo.frame, v: lo.value }, { f: hi.frame, v: lo.value }],
        [{ f: hi.frame, v: lo.value }, { f: hi.frame, v: hi.value }],
      ];
    case "linear":
      return [[{ f: lo.frame, v: lo.value }, { f: hi.frame, v: hi.value }]];
    case "ease_in_out": {
      const pts: CurvePt[] = [];
      for (let j = 0; j <= n; j++) {
        const u = j / n;
        const s = u * u * (3.0 - 2.0 * u);
        pts.push({ f: lo.frame + u * span,
                   v: lo.value + s * (hi.value - lo.value) });
      }
      return [pts];
    }
    case "bezier": {
      // Exact resolved parametric geometry: x = Bx(s)·span, y = By(s) —
      // the same resolved (s,w) and expression ordering as the mirror's
      // bezierSegment/invertBezierTime pair.
      const [so, wo] = resolveTangent(keys, i, "out");
      const [si, wi] = resolveTangent(keys, i + 1, "in");
      const y1 = lo.value + wo * span * so;
      const y2 = hi.value - wi * span * si;
      const pts: CurvePt[] = [];
      for (let j = 0; j <= n; j++) {
        const s = j / n, t = 1.0 - s;
        const bx = 3.0 * t * t * s * wo + 3.0 * t * s * s * (1.0 - wi)
          + s * s * s;
        const by = t * t * t * lo.value + 3.0 * t * t * s * y1
          + 3.0 * t * s * s * y2 + s * s * s * hi.value;
        pts.push({ f: lo.frame + bx * span, v: by });
      }
      return [pts];
    }
    default:
      // Unknown/future interp — evaluate() refuses these too; draw the
      // endpoint levels honestly rather than inventing a curve.
      return [
        [{ f: lo.frame, v: lo.value }, { f: hi.frame, v: lo.value }],
        [{ f: hi.frame, v: lo.value }, { f: hi.frame, v: hi.value }],
      ];
  }
}

export interface GraphKey {
  channelId: string; keyId: string; param: string;
  stored: number; value: number; interp: string;
  /** clip-local display position — null when the domain mapping gives
   *  no clip-local coordinate (reserved domains). */
  disp: number | null;
  /** coordinate in the channel's own edit domain. */
  coord: number | null;
  inClip: boolean;
}

export interface ChannelCurve {
  param: string; channelId: string; enabled: boolean; editable: boolean;
  domain: string; staticValue: number | null;
  /** clip-local-frame polylines for the visible range [f0,f1]. */
  paths: CurvePt[][];
  keys: GraphKey[];
  /** value extrema the fit range must include (canonical bezier
   *  overshoot is never silently clipped). */
  extrema: number[];
}

const EDITABLE_DOMAINS_GM = new Set(["clip_local", "source_content"]);

const chanCoord = (ch: AnimChannelRow, stored: number): number | null =>
  ch.time_domain === "clip_local" ? stored + ch.origin_tl_frames
    : ch.time_domain === "source_content" ? stored : null;

/** Inverse of keyDisplayFrame — a clip-local display position back to
 *  the channel-domain frame (fractional, display math only; callers
 *  quantize through the governed ops). Reserved domains → null. */
export function dispToChannelFrame(
  ch: AnimChannelRow, dispF: number, clip: TimelineClip,
  tl: Pick<TimelineDetail, "fps_num" | "fps_den">,
): number | null {
  if (ch.time_domain === "clip_local") {
    return dispF - ch.origin_tl_frames;
  }
  if (ch.time_domain === "source_content") {
    return clip.in_frame + dispF
      * clip.src_fps_num * tl.fps_den
      / (clip.src_fps_den * tl.fps_num);
  }
  return null;
}

/** Display-space curve for one channel over clip-local [f0, f1].
 *  `ppf` is pixels-per-frame — used only to pick a bounded sampling
 *  density (more visible detail when zoomed in, capped always). */
export function channelCurve(
  ch: AnimChannelRow, clip: TimelineClip,
  tl: Pick<TimelineDetail, "fps_num" | "fps_den">,
  f0: number, f1: number, ppf: number, extent: number,
): ChannelCurve {
  const keys = ch.keys.map((k): GraphKey => {
    const disp = keyDisplayFrame(ch, k.frame, clip, tl);
    return {
      channelId: ch.id, keyId: k.id, param: ch.param,
      stored: k.frame, value: k.value, interp: k.interp,
      disp, coord: chanCoord(ch, k.frame),
      inClip: disp !== null && disp >= 0 && disp < extent,
    };
  });
  const cks = rowKeys(ch);
  const paths: CurvePt[][] = [];
  const extrema: number[] = ch.keys.map((k) => k.value);
  const toDisp = (f: number) => keyDisplayFrame(ch, f, clip, tl);
  // sampling density: ~1 pt per 3 px, bounded [4,96] per segment
  const sub = Math.min(96, Math.max(4, Math.ceil(
    Math.max(1, (f1 - f0) * ppf) / Math.max(1, cks.length) / 3)));

  const flat = (v: number, a: number, b: number): CurvePt[] =>
    [{ f: a, v }, { f: b, v }];

  if (cks.length === 0) {
    const v = ch.static_value ?? PARAMS[ch.param]?.default ?? 0;
    paths.push(flat(v, f0, f1));
  } else {
    const firstD = toDisp(cks[0].frame);
    const lastD = toDisp(cks[cks.length - 1].frame);
    if (firstD !== null && firstD > f0) {
      paths.push(flat(cks[0].value, f0, firstD));
    }
    for (let i = 0; i + 1 < cks.length; i++) {
      const dA = toDisp(cks[i].frame), dB = toDisp(cks[i + 1].frame);
      if (dA === null || dB === null || dB < f0 || dA > f1) continue;
      if (cks[i].interp === "bezier") {
        extrema.push(...bezierYExtrema(cks, i));
      }
      for (const line of segmentPolylines(cks, i, sub)) {
        const mapped: CurvePt[] = [];
        for (const p of line) {
          const d = toDisp(p.f);
          if (d === null) continue;
          mapped.push({ f: d, v: p.v });
        }
        if (mapped.length) paths.push(mapped);
      }
    }
    if (lastD !== null && lastD < f1) {
      paths.push(flat(cks[cks.length - 1].value, lastD, f1));
    }
  }
  return {
    param: ch.param, channelId: ch.id,
    enabled: ch.enabled, editable: EDITABLE_DOMAINS_GM.has(ch.time_domain),
    domain: ch.time_domain, staticValue: ch.static_value,
    paths, keys, extrema,
  };
}

/* ── value ranges + ticks ─────────────────────────────────────────── */

export interface ValueRange { v0: number; v1: number }

/** Fit range covering every key value + segment extremum (overshoot
 *  included) with a small pad; never collapses to a zero-height range. */
export function fitValueRange(curves: ChannelCurve[]): ValueRange {
  let lo = Infinity, hi = -Infinity;
  for (const c of curves) {
    for (const v of c.extrema) {
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
    for (const line of c.paths) {
      for (const p of line) {
        if (p.v < lo) lo = p.v;
        if (p.v > hi) hi = p.v;
      }
    }
  }
  if (!Number.isFinite(lo)) { lo = 0; hi = 1; }
  const span = hi - lo;
  const pad = span > 0 ? span * 0.06
    : Math.max(1e-3, Math.abs(hi) * 0.1);
  return { v0: lo - pad, v1: hi + pad };
}

/** "Nice" 1/2/5·10ᵏ tick step for a value span targeting ~`count` ticks. */
export function niceStep(span: number, count = 5): number {
  if (!(span > 0) || !Number.isFinite(span)) return 1;
  const rough = span / Math.max(1, count);
  const mag = Math.pow(10, Math.floor(Math.log10(rough)));
  for (const m of [1, 2, 5, 10]) {
    if (m * mag >= rough) return m * mag;
  }
  return 10 * mag;
}
export function valueTicks(r: ValueRange, count = 5): number[] {
  const step = niceStep(r.v1 - r.v0, count);
  const out: number[] = [];
  for (let v = Math.ceil(r.v0 / step) * step; v <= r.v1; v += step) {
    out.push(v);
  }
  return out;
}

/* ── tangent handle geometry (channel domain) ────────────────────── */

export interface HandleInfo {
  side: TangentSide;
  /** handle tip position in channel frames/value. */
  tipF: number; tipV: number;
  /** resolved (slope, weight) the evaluator actually uses. */
  s: number; w: number;
  /** authored mode — "auto"/"linear"/"flat" are derived. */
  mode: string;
  /** true when the side explicitly carries manual/unified s+w. */
  authored: boolean;
}

/** Incoming/outgoing handle for keys[i] — only when the adjacent
 *  segment on that side is actually bezier (the tangent shapes a real
 *  curve; hold/linear/ease segments ignore tangent metadata). */
export function handleInfo(
  keys: readonly Keyframe[], i: number, side: TangentSide,
): HandleInfo | null {
  if (side === "out") {
    if (i + 1 >= keys.length || keys[i].interp !== "bezier") return null;
    const span = keys[i + 1].frame - keys[i].frame;
    const [s, w] = resolveTangent(keys, i, "out");
    const spec = curveSide(keys[i], "out");
    return {
      side, tipF: keys[i].frame + w * span,
      tipV: keys[i].value + w * span * s,
      s, w, mode: spec.mode ?? "auto",
      authored: spec.mode === "manual" || spec.mode === "unified",
    };
  }
  if (i <= 0 || keys[i - 1].interp !== "bezier") return null;
  const span = keys[i].frame - keys[i - 1].frame;
  const [s, w] = resolveTangent(keys, i, "in");
  const spec = curveSide(keys[i], "in");
  return {
    side, tipF: keys[i].frame - w * span,
    tipV: keys[i].value - w * span * s,
    s, w, mode: spec.mode ?? "auto",
    authored: spec.mode === "manual" || spec.mode === "unified",
  };
}

/** Convert a dragged handle tip (channel frames/value) back to the
 *  canonical (s,w) the contract stores. `span` is the OWNED segment's
 *  frame span (next−key for out, key−prev for in). Returns an error
 *  string for non-monotonic time geometry — the handle may never cross
 *  its key or the far endpoint (w must stay inside [0,1]). */
export function tipToTangent(
  keyF: number, keyV: number, tipF: number, tipV: number,
  side: TangentSide, span: number, fallbackS: number,
): { s: number; w: number } | { error: string } {
  if (!(span > 0)) return { error: "degenerate segment — no tangent span" };
  const dx = side === "out" ? tipF - keyF : keyF - tipF;
  if (dx < -1e-9) {
    return { error: "handle crossed the key — a tangent handle cannot " +
      "move to the opposite side of its keyframe" };
  }
  const w = dx / span;
  if (w > 1 + 1e-9) {
    return { error: "handle crossed the far endpoint — weight must " +
      "stay inside the segment (w ≤ 1)" };
  }
  if (dx < 1e-9) {
    // Zero-width handle: the slope multiplies w=0 and cannot reshape
    // the curve — keep the resolved slope so the op stays meaningful.
    return { s: fallbackS, w: 0 };
  }
  const s = (tipV - keyV) / (tipF - keyF);
  if (!Number.isFinite(s)) {
    return { error: "handle slope is not finite" };
  }
  return { s, w: Math.min(1, Math.max(0, w)) };
}

/* ── coordinate conversion (screen ⇄ display frames/value) ───────── */

export const frameToX = (f: number, f0: number, ppf: number) =>
  (f - f0) * ppf;
export const xToFrame = (x: number, f0: number, ppf: number) =>
  f0 + x / ppf;
export const valueToY = (v: number, r: ValueRange, h: number) =>
  h - ((v - r.v0) / (r.v1 - r.v0)) * h;
export const yToValue = (y: number, r: ValueRange, h: number) =>
  r.v0 + ((h - y) / h) * (r.v1 - r.v0);

/** Display-space marquee hit test inside one unit lane. */
export function keysInValueRect(
  keys: readonly GraphKey[], fx0: number, fx1: number,
  v0: number, v1: number,
): GraphKey[] {
  const fa = Math.min(fx0, fx1), fb = Math.max(fx0, fx1);
  const va = Math.min(v0, v1), vb = Math.max(v0, v1);
  return keys.filter((k) =>
    k.disp !== null && k.disp >= fa && k.disp <= fb
      && k.value >= va && k.value <= vb);
}

/* ── easing + tangent-mode op helpers (canonical contract shapes) ── */

export const EASING_NAMES = Object.keys(EASINGS).sort();
export { INTERP_MODES };

/** Bound check for a staged value against the canonical param spec —
 *  honest client-side feedback; the governed preview stays authority. */
export function valueBoundIssue(param: string, v: number): string | null {
  const spec = PARAMS[param];
  if (!spec) return `unknown parameter ${param}`;
  if (!Number.isFinite(v)) return `${param}: value must be finite`;
  if (spec.minimum !== null && v < spec.minimum) {
    return `${param}: ${v} below minimum ${spec.minimum}`;
  }
  if (spec.maximum !== null && v > spec.maximum) {
    return `${param}: ${v} above maximum ${spec.maximum}`;
  }
  return null;
}
