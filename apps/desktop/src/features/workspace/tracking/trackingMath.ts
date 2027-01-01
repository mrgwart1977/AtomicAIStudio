/** AVEP-4-I4 — tracking-workspace presentation math.
 *
 * Pure functions only — no DOM, no store. Every mapping is exact and
 * documented: the canvas draws the SOURCE frame (source-domain
 * editing, same convention as MaskPanel/TrackPanel), so observation
 * geometry maps straight into the image; the observation timeline
 * labels SOURCE frames and navigates the shared timeline playhead
 * through the exact occupancy inverse.
 *
 * Nothing here approximates a committed state: evaluated observations
 * always come from the backend eval endpoints; this module only
 * transforms and analyzes what the API returned.
 */
import type {
  TimelineClip, TimelineDetail, TrackObsKind,
  TrackingObservation,
} from "../../../api/types";

/* ── source→canvas fit / pan / zoom ─────────────────────────────── */

/** Letterbox fit of a source image into a canvas viewport. */
export interface FitRect {
  scale: number; offX: number; offY: number;
}
/** Interactive view state — zoom multiplies the fit scale around the
 * canvas centre; pan is a display-space offset. `zoom === 1 &&
 * panX === 0 && panY === 0` is the fitted view. */
export interface SrcView {
  zoom: number; panX: number; panY: number;
}
export const FIT_VIEW: SrcView = { zoom: 1, panX: 0, panY: 0 };
export const ZOOM_MIN = 0.25;
export const ZOOM_MAX = 32;

export function fitSource(
  srcW: number, srcH: number, cw: number, ch: number,
): FitRect {
  if (srcW <= 0 || srcH <= 0 || cw <= 0 || ch <= 0) {
    return { scale: 1, offX: 0, offY: 0 };
  }
  const scale = Math.min(cw / srcW, ch / srcH);
  return { scale, offX: (cw - srcW * scale) / 2,
           offY: (ch - srcH * scale) / 2 };
}

/** Full affine: fit → zoom about the canvas centre → pan. Returns the
 * display position of source point (x, y). */
export function srcToView(
  x: number, y: number,
  srcW: number, srcH: number, cw: number, ch: number,
  view: SrcView,
): [number, number] {
  const f = fitSource(srcW, srcH, cw, ch);
  const cx = cw / 2, cy = ch / 2;
  const bx = f.offX + x * f.scale, by = f.offY + y * f.scale;
  return [cx + (bx - cx) * view.zoom + view.panX,
          cy + (by - cy) * view.zoom + view.panY];
}

/** Exact inverse of srcToView. Returns source coordinates — callers
 * bound the result to [0, srcW]×[0, srcH] when geometry must stay
 * inside the frame. */
export function viewToSrc(
  vx: number, vy: number,
  srcW: number, srcH: number, cw: number, ch: number,
  view: SrcView,
): [number, number] {
  const f = fitSource(srcW, srcH, cw, ch);
  const cx = cw / 2, cy = ch / 2;
  const bx = (vx - view.panX - cx) / view.zoom + cx;
  const by = (vy - view.panY - cy) / view.zoom + cy;
  return [(bx - f.offX) / f.scale, (by - f.offY) / f.scale];
}

/** Display-space distance between two source-space lengths. */
export function srcLenToView(
  len: number, srcW: number, srcH: number,
  cw: number, ch: number, view: SrcView,
): number {
  return len * fitSource(srcW, srcH, cw, ch).scale * view.zoom;
}

/** Pan/zoom wheel step — zoom about the pointer position so the
 * point under the cursor stays put. */
export function zoomAt(
  view: SrcView, vx: number, vy: number, cw: number, ch: number,
  factor: number,
): SrcView {
  const zoom = Math.min(ZOOM_MAX,
    Math.max(ZOOM_MIN, view.zoom * factor));
  if (zoom === view.zoom) return view;
  const k = zoom / view.zoom;
  return { zoom,
    panX: vx - cw / 2 - (vx - cw / 2 - view.panX) * k,
    panY: vy - ch / 2 - (vy - ch / 2 - view.panY) * k };
}

/* ── observation hit-testing ────────────────────────────────────── */

/** Which part of an observation is at view-space point (vx,vy)?
 * Returns "point" | "rect" | "rect-edge:<i>" — edges ordered
 * [left, top, right, bottom]; corners claim edges. `tol` is in
 * display pixels. */
export function hitTestObs(
  obs: TrackingObservation, vx: number, vy: number,
  srcW: number, srcH: number, cw: number, ch: number,
  view: SrcView, tol: number,
): "point" | "rect" | null {
  if (obs.point) {
    const [px, py] = srcToView(obs.point[0], obs.point[1],
      srcW, srcH, cw, ch, view);
    if (Math.hypot(vx - px, vy - py) <= tol) return "point";
    return null;
  }
  if (obs.rect) {
    const [x0, y0] = srcToView(obs.rect[0], obs.rect[1],
      srcW, srcH, cw, ch, view);
    const [x1, y1] = srcToView(
      obs.rect[0] + obs.rect[2], obs.rect[1] + obs.rect[3],
      srcW, srcH, cw, ch, view);
    if (vx >= x0 - tol && vx <= x1 + tol
        && vy >= y0 - tol && vy <= y1 + tol) {
      return "rect";
    }
  }
  return null;
}

/* ── source frame ↔ timeline output frame ───────────────────────── */

/** The clip-local output frame whose presented source frame contains
 * `srcFrame` — the exact occupancy inverse of sourceMapping:
 * src_pos = in + cf·(src_fps/tl_fps), frameIdx = ⌊src_pos⌋, so the
 * FIRST output frame presenting source frame s is
 * cf = ⌈(s − in)·tl_fps/src_fps⌉ (integer math). Returns the
 * absolute timeline frame, or null when the source frame is outside
 * the clip's pinned extent. */
export function srcFrameToTl(
  clip: Pick<TimelineClip, "start_frames" | "in_frame" | "out_frame"
        | "src_fps_num" | "src_fps_den">,
  detail: Pick<TimelineDetail, "fps_num" | "fps_den">,
  srcFrame: number,
): number | null {
  const rel = srcFrame - clip.in_frame;
  if (srcFrame < clip.in_frame || srcFrame >= clip.out_frame) {
    return null;
  }
  const num = rel * detail.fps_num * clip.src_fps_den;
  const den = clip.src_fps_num * detail.fps_den;
  const cf = Math.ceil(num / den - 1e-9);
  return clip.start_frames + Math.max(0, cf);
}

/* ── observation analysis ───────────────────────────────────────── */

export interface Span { from: number; to: number }

/** Contiguous lost/unavailable/occluded intervals — the "lost"
 * intervals correction and camera-fallback workflows navigate. */
export function lostIntervals(
  obs: TrackingObservation[],
): Span[] {
  const out: Span[] = [];
  let cur: Span | null = null;
  const bad = (k: TrackObsKind) =>
    k === "lost" || k === "unavailable" || k === "occluded";
  for (const o of obs) {
    if (bad(o.kind)) {
      if (cur && o.frame === cur.to + 1) cur.to = o.frame;
      else { cur = { from: o.frame, to: o.frame }; out.push(cur); }
    } else cur = null;
  }
  return out;
}

/** Frames carrying a user correction (kind "corrected" or a stored
 * correction_id). Sorted ascending. */
export function correctionFrames(
  obs: TrackingObservation[],
): number[] {
  return obs.filter(
    (o) => o.kind === "corrected" || !!o.correction_id,
  ).map((o) => o.frame);
}

/** Observations below `minConf`, ascending by confidence then frame —
 * the low-confidence review order. */
export function lowConfidenceFrames(
  obs: TrackingObservation[], minConf: number,
): { frame: number; conf: number }[] {
  return obs
    .filter((o) => o.confidence !== null && o.confidence !== undefined
                  && o.confidence < minConf)
    .map((o) => ({ frame: o.frame, conf: o.confidence! }))
    .sort((a, b) => a.conf - b.conf || a.frame - b.frame);
}

/** Next entry in `frames` after `cur` (wraps) — the prev/next
 * navigation convention. `dir` = +1 next, −1 prev. */
export function nextFrame(
  frames: number[], cur: number, dir: 1 | -1,
): number | null {
  if (!frames.length) return null;
  const sorted = [...frames].sort((a, b) => a - b);
  if (dir > 0) {
    const n = sorted.find((f) => f > cur);
    return n ?? sorted[0];
  }
  const p = [...sorted].reverse().find((f) => f < cur);
  return p ?? sorted[sorted.length - 1];
}

/* ── presentation ───────────────────────────────────────────────── */

/** Canonical kind → stroke/fill colour (state never communicated by
 * colour alone — the timeline and legend pair it with shape/label). */
export const KIND_COLOR: Record<TrackObsKind | "selected", string> = {
  observed: "#39d3bb",
  corrected: "#8b7cf6",
  predicted: "#5aa9e8",
  interpolated: "#7e899b",
  occluded: "#e8b45a",
  lost: "#e26d6d",
  unavailable: "#5a3d4a",
  selected: "#edf3ff",
};

export const KIND_LABEL: Record<TrackObsKind, string> = {
  observed: "observed",
  corrected: "corrected",
  predicted: "predicted",
  interpolated: "interpolated",
  occluded: "occluded",
  lost: "lost",
  unavailable: "unavailable",
};

/** Confidence display band — 0 none, 1 low (<0.35), 2 mid (<0.7),
 * 3 high. */
export function confBand(c: number | null | undefined): 0 | 1 | 2 | 3 {
  if (c === null || c === undefined) return 0;
  if (c < 0.35) return 1;
  if (c < 0.7) return 2;
  return 3;
}

/** Bounded strip window for long timelines: at most `radius*2+1`
 * frames centred on `center`, clamped to [0, frames). */
export function stripWindow(
  center: number, frames: number, radius: number,
): { from: number; to: number } {
  const w = radius * 2 + 1;
  if (frames <= w) return { from: 0, to: Math.max(0, frames - 1) };
  let from = Math.max(0, center - radius);
  if (from + w > frames) from = frames - w;
  return { from, to: from + w - 1 };
}

/** Package J — bounded tracking-health summary over a set of
 * targets, computed from canonical stored rows only (each track's
 * own min_confidence is the low-confidence threshold). Pure
 * presentation — never rewrites observation data. */
export interface TrackHealth {
  targets: number; enabled: number;
  lost: number; corrected: number; lowConf: number;
}
export function trackHealth(
  tracks: { enabled: boolean;
            doc: { observations: TrackingObservation[];
                   method: { min_confidence: number } } }[],
): TrackHealth {
  const h: TrackHealth = { targets: tracks.length, enabled: 0,
    lost: 0, corrected: 0, lowConf: 0 };
  for (const t of tracks) {
    if (t.enabled) h.enabled += 1;
    const minC = t.doc.method?.min_confidence ?? 0.55;
    for (const o of t.doc.observations) {
      if (o.kind === "lost" || o.kind === "unavailable"
          || o.kind === "occluded") h.lost += 1;
      if (o.kind === "corrected" || o.correction_id) {
        h.corrected += 1;
      }
      if (o.confidence !== null && o.confidence !== undefined
          && o.confidence < minC) h.lowConf += 1;
    }
  }
  return h;
}

/** Trailing number used to name duplicated/generated targets. */
export function nextCopyName(existing: string[], base: string): string {
  if (!existing.includes(base)) return base;
  let i = 2;
  while (existing.includes(`${base} ${i}`)) i += 1;
  return `${base} ${i}`;
}
