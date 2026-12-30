/** P-5 — coverage-map fetch + the bounded playhead-aware prefetch
 * plan (Package D). `planPrefetch` mirrors the canonical Python rule
 * (`app/domain/hybrid_preview.py#plan_prefetch`) verbatim — same
 * targets, same order, same finite limits. The orchestration that
 * consumes this plan is itself bounded by the backend's preview-time
 * admission (max queued jobs, max pending frames, 512-frame segments,
 * request-byte bound) — the client policy is the tighter inner bound.
 */
import { getPreviewCoverage } from "../../../api/client";
import type {
  CoverageInterval, HybridMode, PreviewCoverageDoc,
} from "../../../api/types";

export async function fetchCoverage(
  projectId: string, timelineId: string, profile: string,
): Promise<PreviewCoverageDoc | null> {
  try {
    return await getPreviewCoverage(projectId, timelineId, profile);
  } catch {
    /* Coverage is an honest read of canonical state — a fetch
     * failure degrades to the legacy fallback path, never to a
     * guessed classification. */
    return null;
  }
}

export interface PrefetchRequest {
  start_frame: number;
  end_frame: number;
}

/** P-6 — preparation strategies (mirrors PREFETCH_STRATEGIES):
 * `adaptive` tracks travel direction (forward lookahead / reverse
 * look-behind / paused keeps a bounded back margin); `fixed` is the
 * original forward-only window; `off` disables automatic
 * preparation. */
export type PrepStrategy = "adaptive" | "fixed" | "off";

/** Mirrors hybrid_preview.preparation_window EXACTLY — the half-open
 * window [lo, hi) the bounded preparation currently covers.
 * direction: +1 forward, -1 reverse, 0 paused/editing. `limits`
 * carries lookahead + backMargin. */
export function preparationWindow(
  playhead: number,
  direction: number,
  strategy: PrepStrategy,
  limits: { lookahead: number; backMargin: number },
): [number, number] | null {
  if (strategy === "off") return null;
  if (strategy === "adaptive" && direction < 0) {
    return [playhead - limits.lookahead, playhead];
  }
  if (strategy === "adaptive" && direction === 0) {
    return [playhead - limits.backMargin, playhead + limits.lookahead];
  }
  return [playhead, playhead + limits.lookahead];
}

/** Mirrors hybrid_preview.obsolete_requests EXACTLY — issued
 * automatic requests wholly outside the active preparation window;
 * reprioritization after a seek/direction change leaves them
 * obsolete (the caller cancels through the governed job-cancel
 * path). */
export function obsoleteRequests(
  issued: PrefetchRequest[],
  playhead: number,
  direction: number,
  strategy: PrepStrategy,
  limits: { lookahead: number; backMargin: number },
): PrefetchRequest[] {
  const w = preparationWindow(playhead, direction, strategy, limits);
  if (w === null) return issued.map((r) => ({ ...r }));
  const [lo, hi] = w;
  return issued.filter((r) => !(r.start_frame < hi && r.end_frame > lo));
}

/** Mirrors hybrid_preview.plan_prefetch EXACTLY.
 *
 * Targets: only intervals with NO rendered coverage in flight
 * (`rendered === "missing"`) — 'generating' rows are the dedupe
 * (never re-requested), 'failed'/'stale' rows are never auto-retried
 * (a failed generation needs an explicit user action). Mode gating:
 * auto → rendered-required intervals only; rendered → all uncovered
 * intervals; original/proxy → nothing; `off` strategy → nothing.
 * Order: the playhead interval first, then travel order (forward:
 * ascending start; reverse: descending end). Each request is the
 * bounded slice of (interval ∩ window) nearest the playhead,
 * clipped to `max_segment_frames` AND the remaining budget.
 */
export function planPrefetch(
  mode: HybridMode,
  ivs: CoverageInterval[],
  playhead: number,
  limits: {
    lookahead: number;
    maxAuto: number;
    maxSegmentFrames: number;
    backMargin: number;
  },
  outstandingFrames = 0,
  direction = 0,
  strategy: PrepStrategy = "adaptive",
): PrefetchRequest[] {
  const w = preparationWindow(playhead, direction, strategy, limits);
  if ((mode !== "auto" && mode !== "rendered") || w === null) return [];
  const [lo, hi] = w;
  let budget = limits.lookahead - outstandingFrames;
  if (budget <= 0) return [];
  const wants = (iv: CoverageInterval) =>
    mode === "auto" ? iv.requires_rendered : true;
  const targets = ivs.filter((iv) =>
    iv.rendered === "missing" && wants(iv)
    && iv.end > lo && iv.start < hi);
  targets.sort((a, b) =>
    Number(!(a.start <= playhead && playhead < a.end))
      - Number(!(b.start <= playhead && playhead < b.end))
    || (direction < 0 ? b.end - a.end : a.start - b.start));
  const reqs: PrefetchRequest[] = [];
  for (const iv of targets) {
    const s0 = Math.max(iv.start, lo);
    const e0 = Math.min(iv.end, hi);
    if (e0 <= s0) continue;
    let s: number, e: number;
    if (direction < 0) {
      s = Math.max(s0, e0 - limits.maxSegmentFrames, e0 - budget);
      e = e0;
    } else {
      s = s0;
      e = Math.min(e0, s + limits.maxSegmentFrames, s + budget);
    }
    if (e <= s || reqs.length >= limits.maxAuto) break;
    reqs.push({ start_frame: s, end_frame: e });
    budget -= e - s;
  }
  return reqs;
}

/** Outstanding auto-request frames: generating rows overlapping the
 * lookahead window count against the budget (the client mirror of
 * the admission `pending_frames` bound). */
export function generatingFrames(
  segs: { start_frame: number; end_frame: number; status: string;
    profile: string }[],
  profile: string,
): number {
  return segs.reduce((acc, r) => acc + (
    r.status === "generating" && r.profile === profile
      ? r.end_frame - r.start_frame : 0), 0);
}
