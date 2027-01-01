/** AVEP-4-I4 — per-target observation timeline.
 *
 * One strip per visible target over a bounded source-frame window
 * (presentation window — the underlying document/eval rows are never
 * mutated here). Markers carry state by shape AND colour: observed
 * dot · corrected diamond · predicted hollow dot · interpolated tick
 * · occluded triangle · lost bar · unavailable gap. Click a marker to
 * move the shared playhead to the output frame presenting that
 * source frame (exact occupancy inverse); drag on a strip selects a
 * source-frame range for bounded retracking.
 */
import { useMemo, useRef } from "react";
import type {
  TimelineClip, TimelineDetail, TrackObsKind,
  TrackingObservation, TrackingTrackRow,
} from "../../../api/types";
import { KIND_COLOR, KIND_LABEL, srcFrameToTl, stripWindow }
  from "./trackingMath";

export interface ObsRow {
  track: TrackingTrackRow;
  /** Evaluated rows covering the window (eval-range, bounded). */
  obs: TrackingObservation[];
}

const RADIUS = 90;   // ≤181 frames per strip — bounded DOM

export function ObsTimeline({
  detail, clip, srcFrames, rows, srcFrame,
  selectedTrackId, onSelectTrack, onNavigate,
  stateFilter, selRange, onSelRange,
}: {
  detail: TimelineDetail;
  clip: TimelineClip;
  /** Pinned source extent length for the window bounds. */
  srcFrames: number;
  rows: ObsRow[];
  /** Source frame currently presented (null = outside occupancy). */
  srcFrame: number | null;
  selectedTrackId: string | null;
  onSelectTrack: (id: string) => void;
  /** Navigate the shared playhead to an absolute timeline frame. */
  onNavigate: (tlFrame: number) => void;
  /** Highlight/dim a single observation state (null = all states). */
  stateFilter: TrackObsKind | null;
  /** Selected source-frame range (retrack input) or null. */
  selRange: { from: number; to: number } | null;
  onSelRange: (r: { from: number; to: number } | null) => void;
}) {
  const center = srcFrame ?? Math.floor(srcFrames / 2);
  const win = stripWindow(center, srcFrames, RADIUS);
  const dragFrom = useRef<number | null>(null);
  const el = useRef<HTMLDivElement | null>(null);

  const byFrame = useMemo(() => {
    const m = new Map<string, Map<number, TrackingObservation>>();
    for (const r of rows) {
      const inner = new Map<number, TrackingObservation>();
      for (const o of r.obs) {
        if (o.frame >= win.from && o.frame <= win.to) {
          inner.set(o.frame, o);
        }
      }
      m.set(r.track.id, inner);
    }
    return m;
  }, [rows, win.from, win.to]);

  const span = Math.max(1, win.to - win.from + 1);
  const xFor = (f: number) =>
    `${((f - win.from) / span) * 100}%`;

  const navToSrc = (f: number) => {
    const n = srcFrameToTl(clip, detail, f);
    if (n !== null) onNavigate(n);
  };

  const srcAtClient = (clientX: number) => {
    const r = el.current?.getBoundingClientRect();
    if (!r || r.width <= 0) return null;
    const t = Math.min(1, Math.max(0, (clientX - r.left) / r.width));
    return Math.round(win.from + t * (span - 1));
  };

  const onPointerDown = (e: React.PointerEvent) => {
    const f = srcAtClient(e.clientX);
    if (f === null) return;
    dragFrom.current = f;
    onSelRange({ from: f, to: f });
    (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent) => {
    if (dragFrom.current === null) return;
    const f = srcAtClient(e.clientX);
    if (f === null) return;
    onSelRange({ from: Math.min(dragFrom.current, f),
                 to: Math.max(dragFrom.current, f) });
  };
  const onPointerUp = (e: React.PointerEvent) => {
    const d = dragFrom.current;
    dragFrom.current = null;
    if (d === null) return;
    const f = srcAtClient(e.clientX);
    /* A click (no drag) navigates; a drag keeps the selection. */
    if (f === null) return;
    if (f === d) { onSelRange(null); navToSrc(f); }
  };

  const glyph = (o: TrackingObservation): string => ({
    observed: "●", corrected: "◆", predicted: "○",
    interpolated: "▪", occluded: "▲", lost: "▮",
    unavailable: "·",
  } as Record<TrackObsKind, string>)[o.kind];

  return (
    <div data-testid="obs-timeline"
         className="rounded border border-line bg-panel p-2">
      <div className="flex items-center justify-between text-[10px]
                      text-faint">
        <span>observation timeline · source frames {win.from}–{win.to}
          {srcFrames > win.to - win.from + 1
            ? ` of ${srcFrames}` : ""}</span>
        {selRange && (
          <button type="button"
                  className="rounded border border-line px-1
                             text-[10px] text-muted hover:text-fg"
                  onClick={() => onSelRange(null)}>
            clear range {selRange.from}–{selRange.to}</button>
        )}
      </div>
      {/* ruler */}
      <div ref={el}
           className="relative mt-1 h-5 rounded bg-card
                      cursor-ew-resize touch-none select-none"
           onPointerDown={onPointerDown}
           onPointerMove={onPointerMove}
           onPointerUp={onPointerUp}
           aria-label="source-frame ruler (drag selects a range)">
        {Array.from({ length: 5 }, (_, i) => {
          const f = win.from + Math.round((span - 1) * i / 4);
          return (
            <span key={i}
                  className="absolute top-0.5 text-[9px] text-faint"
                  style={{ left: xFor(f) }}>{f}</span>
          );
        })}
        {selRange && (
          <div className="absolute inset-y-0 bg-violet/30
                          border-x border-violet"
               style={{ left: xFor(selRange.from),
                        right: `${100 - ((selRange.to - win.from + 1)
                          / span) * 100}%` }}/>
        )}
        {srcFrame !== null && srcFrame >= win.from
         && srcFrame <= win.to && (
          <div className="absolute inset-y-0 w-px bg-fg"
               style={{ left: xFor(srcFrame) }}/>
        )}
      </div>
      {/* strips */}
      {rows.map((r) => {
        const inner = byFrame.get(r.track.id);
        const dim = !r.track.enabled;
        return (
          <button key={r.track.id} type="button"
                  data-testid={`obs-strip-${r.track.id.slice(-6)}`}
                  className={`mt-1 flex h-4 w-full items-center
                              rounded text-left ${
                      r.track.id === selectedTrackId
                        ? "bg-card-hi" : "bg-card"} ${
                      dim ? "opacity-40" : ""}`}
                  onClick={() => onSelectTrack(r.track.id)}
                  aria-label={`observations for ${r.track.name}`}>
            <span className="w-28 shrink-0 truncate px-1 text-[10px]
                             text-muted">
              {r.track.name}{dim ? " (disabled)" : ""}</span>
            <span className="relative h-full flex-1">
              {Array.from(inner?.values() ?? []).map((o) => {
                const filtered = stateFilter
                  && o.kind !== stateFilter;
                return (
                  <span key={o.frame}
                        title={`${o.frame} · ${KIND_LABEL[o.kind]}${
                          o.confidence !== null
                          && o.confidence !== undefined
                            ? ` · conf ${o.confidence.toFixed(2)}`
                            : ""}`}
                        className="absolute cursor-pointer"
                        style={{ left: xFor(o.frame),
                                 color: KIND_COLOR[o.kind],
                                 opacity: filtered ? 0.15 : 1 }}
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectTrack(r.track.id);
                          navToSrc(o.frame);
                        }}>
                    {glyph(o)}</span>
                );
              })}
            </span>
          </button>
        );
      })}
      <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5
                      text-[9px] text-faint">
        {(["observed", "corrected", "predicted", "interpolated",
           "occluded", "lost", "unavailable"] as TrackObsKind[])
          .map((k) => (
            <span key={k} className="flex items-center gap-0.5">
              <span style={{ color: KIND_COLOR[k] }}>{glyph(
                { frame: 0, kind: k, visible: true,
                  confidence: null, provenance: {} })}</span>
              {KIND_LABEL[k]}</span>
          ))}
      </div>
    </div>
  );
}
