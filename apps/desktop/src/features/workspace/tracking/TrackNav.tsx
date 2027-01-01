/** AVEP-4-I4 — target + clip navigator (workspace left rail).
 *
 * Picks the focused clip (the workspace's source domain), lists the
 * tracked targets in scope — clip-bound, timeline-bound and
 * unscoped project targets are all reachable (multi-clip targets
 * address geometry across clips; the scope badge says which). The
 * row filter is presentation-only; per-target overlay visibility is
 * presentation-only too — neither mutates tracking state.
 */
import { useState } from "react";
import type {
  TimelineClip, TimelineDetail, TrackObsKind,
  TrackingTrackRow,
} from "../../../api/types";
import { occEnd } from "../preview/frameMap";
import { KIND_LABEL, trackHealth } from "./trackingMath";

export type TrackScope = "clip" | "timeline" | "project";

export function scopeOf(
  t: TrackingTrackRow, clip: TimelineClip | null,
  detail: TimelineDetail | null,
): TrackScope {
  if (clip && t.clip_id === clip.id) return "clip";
  if (detail && t.timeline_id === detail.id) return "timeline";
  return "project";
}

const STATE_CHOICES: (TrackObsKind | null)[] = [
  null, "observed", "corrected", "predicted", "occluded",
  "lost", "unavailable",
];

export function TrackNav({
  detail, clip, onSelectClip,
  tracks, selectedTrackId, onSelectTrack,
  overlayOn, onToggleOverlay,
  stateFilter, onStateFilter,
  reviewFilter, onRequestCreate,
}: {
  detail: TimelineDetail;
  clip: TimelineClip | null;
  onSelectClip: (id: string) => void;
  tracks: TrackingTrackRow[];
  selectedTrackId: string | null;
  onSelectTrack: (id: string | null) => void;
  overlayOn: (id: string) => boolean;
  onToggleOverlay: (id: string) => void;
  stateFilter: TrackObsKind | null;
  onStateFilter: (k: TrackObsKind | null) => void;
  /** Assistant-applied review filter (presentation-only). */
  reviewFilter: { enabledOnly: boolean;
                  belowConfidence: number | null } | null;
  onRequestCreate: () => void;
}) {
  const [q, setQ] = useState("");
  const pictureClips = detail.clips.filter((c) => {
    const t = detail.tracks.find((x) => x.id === c.track_id);
    return t && t.kind !== "audio" && t.visible;
  });
  const visible = tracks.filter((t) => {
    if (reviewFilter?.enabledOnly && !t.enabled) return false;
    /* "state: X" narrows to targets carrying ≥1 canonical observation
     * of that kind — the same granularity the observation strips dim
     * and the health summary counts. */
    if (stateFilter && !t.doc.observations.some(
          (o) => o.kind === stateFilter)) {
      return false;
    }
    if (q && !t.name.toLowerCase().includes(q.toLowerCase())) {
      return false;
    }
    return true;
  });
  const health = trackHealth(visible);
  return (
    <div data-testid="track-nav"
         className="flex h-full flex-col gap-2 overflow-y-auto">
      <div>
        <h3 className="text-[11px] font-semibold uppercase
                       tracking-wide text-faint">clip</h3>
        <select data-testid="track-clip-select"
                className="mt-1 w-full rounded border border-line
                           bg-card px-1.5 py-1 text-xs text-fg"
                value={clip?.id ?? ""}
                onChange={(e) => onSelectClip(e.target.value)}>
          {clip === null && <option value="">— pick a clip —</option>}
          {pictureClips.map((c) => (
            <option key={c.id} value={c.id}>
              {c.id.slice(-6)} · [{c.start_frames},
               {occEnd(c, detail.fps_num, detail.fps_den)}) ·
               src {c.in_frame}–{c.out_frame}
            </option>
          ))}
        </select>
      </div>
      <div>
        <div className="flex items-center justify-between">
          <h3 className="text-[11px] font-semibold uppercase
                         tracking-wide text-faint">targets</h3>
          <button type="button"
                  className="rounded border border-line px-1.5
                             text-[10px] text-muted hover:text-fg"
                  onClick={onRequestCreate}>+ new</button>
        </div>
        <input value={q} onChange={(e) => setQ(e.target.value)}
               placeholder="filter by name"
               className="mt-1 w-full rounded border border-line
                          bg-card px-1.5 py-1 text-xs text-fg
                          placeholder:text-faint"/>
        <select data-testid="track-state-filter"
                className="mt-1 w-full rounded border border-line
                           bg-card px-1.5 py-1 text-xs text-fg"
                value={stateFilter ?? ""}
                onChange={(e) => onStateFilter(
                  (e.target.value || null) as TrackObsKind | null)}>
          {STATE_CHOICES.map((k) => (
            <option key={k ?? "all"} value={k ?? ""}>
              {k === null ? "all states" : `state: ${KIND_LABEL[k]}`}
            </option>
          ))}
        </select>
        {visible.length > 0 && (
          <p data-testid="track-health"
             className="mt-1 text-[9px] text-faint">
            {health.targets} target{health.targets === 1 ? "" : "s"}
            {" · "}{health.enabled} enabled
            {" · "}{health.lost} lost
            {" · "}{health.corrected} corrected
            {" · "}{health.lowConf} low-confidence
          </p>)}
        <div data-testid="track-target-list" className="mt-1 space-y-0.5">
          {visible.map((t) => {
            const sc = scopeOf(t, clip, detail);
            return (
              <div key={t.id}
                   className={`flex items-center gap-1 rounded px-1
                               py-0.5 text-xs ${
                     t.id === selectedTrackId
                       ? "bg-card-hi text-fg" : "text-muted"}`}>
                <button type="button"
                        className="shrink-0 rounded border border-line
                                   px-1 text-[9px]"
                        title={overlayOn(t.id)
                          ? "hide overlay" : "show overlay"}
                        aria-label={`overlay ${t.name}`}
                        onClick={() => onToggleOverlay(t.id)}>
                  {overlayOn(t.id) ? "◉" : "○"}</button>
                <button type="button"
                        data-testid={`nav-target-${t.id.slice(-6)}`}
                        className="min-w-0 flex-1 truncate text-left"
                        onClick={() => onSelectTrack(t.id)}>
                  {t.name}
                  <span className="ml-1 text-[9px] text-faint">
                    {t.kind} · {sc}{t.enabled ? "" : " · disabled"}
                  </span>
                </button>
              </div>
            );
          })}
          {!visible.length && (
            <p className="px-1 py-1 text-[10px] text-faint">
              no targets in scope — create one to begin tracking</p>
          )}
        </div>
      </div>
    </div>
  );
}
