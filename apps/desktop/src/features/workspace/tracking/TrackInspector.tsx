/** AVEP-4-I4 — context-sensitive target inspector.
 *
 * Bound to THE shared selected target (editTrackId) — never an
 * independent selection. With no target it shows the bounded create
 * form (anchor at the displayed source frame). Every mutation emits
 * an InspectorAction the workspace pages through the governed
 * preview → approval → commit envelope; nothing here commits
 * directly or approximates committed state.
 */
import { useState } from "react";
import type {
  TimelineClip, TimelineDetail, TrackMethod,
  TrackingObservation, TrackingTrackRow,
} from "../../../api/types";
import { KIND_LABEL, correctionFrames, nextCopyName }
  from "./trackingMath";
import type { TrackOp } from "../anim/trackBridge";

export type InspectorAction =
  | { type: "create"; name: string; kind: "point" | "rect";
      anchor: Record<string, unknown> }
  | { type: "ops"; label: string; track: TrackingTrackRow;
      ops: TrackOp[] }
  | { type: "delete"; track: TrackingTrackRow }
  | { type: "duplicate"; track: TrackingTrackRow; name: string }
  | { type: "retrack"; track: TrackingTrackRow;
      from: number; to: number; direction: "forward" | "backward" };

const NUM = (v: number | null, d: number) =>
  v === null || Number.isNaN(v) ? d : v;

function NumField({ label, value, onChange, step = 1, width }: {
  label: string; value: number;
  onChange: (v: number) => void; step?: number; width?: string;
}) {
  return (
    <label className="text-muted text-[11px]">{label}
      <input type="number" step={step} value={value}
             onChange={(e) => onChange(NUM(e.target.valueAsNumber, value))}
             className={`mt-0.5 block ${width ?? "w-16"} rounded border
                         border-line bg-card px-1 py-0.5 text-fg`}/>
    </label>
  );
}

export function TrackInspector({
  track, tracks, clip, srcFrame, obs,
  selRange, busy, onAction, onNavigateSrc, createMode, onCreateMode,
}: {
  track: TrackingTrackRow | null;
  tracks: TrackingTrackRow[];
  clip: TimelineClip | null;
  detail: TimelineDetail;
  srcFrame: number | null;
  /** Evaluated observation at the displayed source frame. */
  obs: TrackingObservation | null;
  selRange: { from: number; to: number } | null;
  busy: boolean;
  onAction: (a: InspectorAction) => void;
  onNavigateSrc: (srcFrame: number) => void;
  createMode: boolean;
  onCreateMode: (v: boolean) => void;
}) {
  const [createKind, setCreateKind] =
    useState<"point" | "rect">("point");
  const [createName, setCreateName] = useState("");
  const [rename, setRename] = useState<string | null>(null);
  const [methodOpen, setMethodOpen] = useState(false);
  const [method, setMethod] = useState<TrackMethod | null>(null);
  const [retrackOpen, setRetrackOpen] = useState(false);
  const [rtFrom, setRtFrom] = useState(0);
  const [rtTo, setRtTo] = useState(0);
  const [rtDir, setRtDir] =
    useState<"forward" | "backward">("forward");

  /* ── create form ── */
  if (!track || createMode) {
    const canAnchor = clip !== null && srcFrame !== null;
    return (
      <div data-testid="track-create"
           className="rounded border border-line bg-panel p-2">
        <h4 className="text-[11px] font-semibold uppercase
                       tracking-wide text-faint">new target</h4>
        <p className="mt-0.5 text-[10px] text-faint">
          anchors at source frame {srcFrame ?? "—"} on the focused
          clip's pinned source{clip ? ` (${clip.id.slice(-6)})` : ""}
        </p>
        <input value={createName}
               onChange={(e) => setCreateName(e.target.value)}
               placeholder="target name"
               data-testid="track-create-name"
               className="mt-1 w-full rounded border border-line
                          bg-card px-1.5 py-1 text-xs text-fg"/>
        <div className="mt-1 flex gap-1">
          {(["point", "rect"] as const).map((k) => (
            <button key={k} type="button"
                    data-testid={`track-create-kind-${k}`}
                    className={`rounded border px-2 py-0.5 text-[11px] ${
                      createKind === k
                        ? "border-violet text-fg" : "border-line text-muted"}`}
                    onClick={() => setCreateKind(k)}>{k}</button>
          ))}
        </div>
        <p className="mt-1 text-[10px] text-faint">
          anchor geometry: {createKind === "point"
            ? "source centre — drag it onto the subject after create"
            : "centred quarter-size region — resize on the canvas"}
        </p>
        <button type="button"
                data-testid="track-create-commit"
                disabled={busy || !canAnchor}
                className="mt-2 w-full rounded border border-action
                           bg-action/20 px-2 py-1 text-xs text-fg
                           disabled:opacity-40"
                onClick={() => {
                  if (!clip || srcFrame === null) return;
                  const anchor = createKind === "point"
                    ? { frame: srcFrame,
                        point: null /* resolved by page centre */ }
                    : { frame: srcFrame, rect: null };
                  onAction({ type: "create",
                    name: createName.trim(), kind: createKind,
                    anchor });
                  setCreateName("");
                  onCreateMode(false);
                }}>
          stage target create{busy ? "…" : ""}</button>
      </div>
    );
  }

  const doc = track.doc;
  const m = method ?? doc.method;
  const corr = correctionFrames(doc.observations);
  const canRetrack = track.kind === "point" || track.kind === "rect";

  return (
    <div data-testid="track-inspector"
         className="flex flex-col gap-2 overflow-y-auto">
      <div className="rounded border border-line bg-panel p-2">
        <div className="flex items-center justify-between">
          <h4 className="text-[11px] font-semibold uppercase
                         tracking-wide text-faint">
            {track.name}</h4>
          <span className="text-[9px] text-faint">
            r{track.revision} · {track.kind}</span>
        </div>
        <div className="mt-1 flex items-center gap-1 text-[11px]">
          <input value={rename ?? track.name}
                 onChange={(e) => setRename(e.target.value)}
                 className="w-full rounded border border-line bg-card
                            px-1 py-0.5 text-fg"/>
          <button type="button" disabled={busy || !rename?.trim()}
                  className="rounded border border-line px-1 text-[10px]
                             text-muted disabled:opacity-40"
                  onClick={() => {
                    if (!rename?.trim()) return;
                    onAction({ type: "ops", label: `rename → ${rename}`,
                      track, ops: [{ op: "trk.name",
                                     name: rename.trim() }] });
                    setRename(null);
                  }}>rename</button>
        </div>
        <div className="mt-1 flex gap-1">
          <button type="button" disabled={busy}
                  data-testid="track-enable-toggle"
                  className="flex-1 rounded border border-line px-1
                             py-0.5 text-[10px] text-muted
                             hover:text-fg disabled:opacity-40"
                  onClick={() => onAction({ type: "ops",
                    label: track.enabled ? "disable" : "enable",
                    track, ops: [{ op: track.enabled
                      ? "trk.disable" : "trk.enable" }] })}>
            {track.enabled ? "enabled — click to disable"
                           : "disabled — click to enable"}</button>
          <button type="button" disabled={busy}
                  className="rounded border border-line px-1 text-[10px]
                             text-muted hover:text-fg"
                  onClick={() => onAction({ type: "duplicate", track,
                    name: nextCopyName(
                      tracks.map((t) => t.name),
                      `${track.name} copy`) })}>
            duplicate</button>
        </div>
      </div>

      <div className="rounded border border-line bg-panel p-2">
        <h4 className="text-[11px] font-semibold uppercase
                       tracking-wide text-faint">at playhead</h4>
        {obs ? (
          <div className="mt-0.5 text-[11px] text-muted"
               data-testid="track-obs">
            <div>frame {obs.frame} · <b
              className="text-fg">{KIND_LABEL[obs.kind]}</b>
              {obs.confidence !== null && obs.confidence !== undefined
                ? ` · conf ${obs.confidence.toFixed(3)}` : ""}</div>
            {obs.point && <div>point ({obs.point[0]}, {obs.point[1]})
              src-px</div>}
            {obs.rect && <div>rect ({obs.rect.join(", ")}) src-px</div>}
            {obs.correction_id &&
              <div className="text-violet">manual correction
                {` ${obs.correction_id.slice(-6)}`}</div>}
          </div>
        ) : (
          <p className="text-[10px] text-faint">
            playhead outside the pinned occupancy</p>
        )}
        <div className="mt-1 flex gap-1">
          <button type="button" disabled={busy || srcFrame === null}
                  data-testid="track-mark-lost"
                  className="rounded border border-line px-1 text-[10px]
                             text-muted hover:text-fg
                             disabled:opacity-40"
                  onClick={() => srcFrame !== null && onAction({
                    type: "ops", label: `mark lost @${srcFrame}`,
                    track, ops: [{ op: "trk.mark", frame: srcFrame,
                                     kind: "lost" }] })}>
            mark lost</button>
          <button type="button" disabled={busy || srcFrame === null}
                  className="rounded border border-line px-1 text-[10px]
                             text-muted hover:text-fg
                             disabled:opacity-40"
                  onClick={() => srcFrame !== null && onAction({
                    type: "ops",
                    label: `mark unavailable @${srcFrame}`,
                    track, ops: [{ op: "trk.mark", frame: srcFrame,
                                     kind: "unavailable" }] })}>
            mark unavailable</button>
          {selRange && (
            <button type="button" disabled={busy}
                    className="rounded border border-line px-1
                               text-[10px] text-muted hover:text-fg
                               disabled:opacity-40"
                    onClick={() => onAction({ type: "ops",
                      label: `clear obs ${selRange.from}–${selRange.to}`,
                      track, ops: [{ op: "trk.obs.clear_range",
                        from_frame: selRange.from,
                        to_frame: selRange.to + 1 }] })}>
              clear {selRange.from}–{selRange.to}</button>
          )}
        </div>
      </div>

      <div className="rounded border border-line bg-panel p-2">
        <button type="button"
                className="w-full text-left text-[11px] font-semibold
                           uppercase tracking-wide text-faint"
                onClick={() => setMethodOpen(!methodOpen)}>
          tracking method {methodOpen ? "▾" : "▸"}</button>
        {methodOpen && m && (
          <div className="mt-1 grid grid-cols-2 gap-x-2 gap-y-1">
            <NumField label="template px" value={m.template_px}
                      onChange={(v) => setMethod({ ...m, template_px: v })}/>
            <NumField label="search radius" value={m.search_radius_px}
                      onChange={(v) => setMethod({ ...m, search_radius_px: v })}/>
            <NumField label="min conf" step={0.05}
                      value={m.min_confidence}
                      onChange={(v) => setMethod({ ...m, min_confidence: v })}/>
            <NumField label="occlude conf" step={0.05}
                      value={m.occlude_confidence}
                      onChange={(v) => setMethod({ ...m, occlude_confidence: v })}/>
            <NumField label="ambig margin" step={0.05}
                      value={m.ambiguity_margin}
                      onChange={(v) => setMethod({ ...m, ambiguity_margin: v })}/>
            <NumField label="reacquire f"
                      value={m.reacquire_frames}
                      onChange={(v) => setMethod({ ...m, reacquire_frames: v })}/>
            <label className="text-muted text-[11px]">interp
              <select value={m.interp}
                      onChange={(e) => setMethod({ ...m,
                        interp: e.target.value })}
                      className="mt-0.5 block w-full rounded border
                                 border-line bg-card px-1 py-0.5 text-fg">
                <option value="linear">linear</option>
                <option value="hold">hold</option>
              </select></label>
            <label className="flex items-end gap-1 text-muted
                              text-[11px]">
              <input type="checkbox" checked={m.bridge_lost}
                     onChange={(e) => setMethod({ ...m,
                       bridge_lost: e.target.checked })}/>
              bridge lost</label>
            <button type="button" disabled={busy || !method}
                    className="col-span-2 rounded border border-line
                               px-1 py-0.5 text-[10px] text-muted
                               hover:text-fg disabled:opacity-40"
                    onClick={() => {
                      if (!method) return;
                      onAction({ type: "ops", label: "method update",
                        track, ops: [{ op: "trk.method", method }] });
                      setMethod(null);
                    }}>stage method update</button>
          </div>
        )}
      </div>

      <div className="rounded border border-line bg-panel p-2">
        <h4 className="text-[11px] font-semibold uppercase
                       tracking-wide text-faint">
          corrections ({corr.length})</h4>
        <div className="mt-1 max-h-28 space-y-0.5 overflow-y-auto">
          {doc.observations
            .filter((o) => o.kind === "corrected" || o.correction_id)
            .map((o) => (
              <div key={o.frame}
                   className="flex items-center gap-1 text-[10px]
                              text-muted">
                <button type="button"
                        className="text-teal hover:underline"
                        onClick={() => onNavigateSrc(o.frame)}>
                  @{o.frame}</button>
                <span className="flex-1 truncate">
                  {o.point ? `(${o.point.join(", ")})`
                   : o.rect ? `rect ${o.rect.join(", ")}` : "—"}</span>
                {o.correction_id && (
                  <button type="button" disabled={busy}
                          className="rounded border border-line px-1
                                     text-danger disabled:opacity-40"
                          onClick={() => onAction({ type: "ops",
                            label: `delete correction @${o.frame}`,
                            track, ops: [{ op: "trk.correct.delete",
                              correction_id: o.correction_id }] })}>
                    del</button>
                )}
              </div>
            ))}
          {!corr.length && (
            <p className="text-[10px] text-faint">
              no manual corrections — drag an observation on the
              canvas to correct it</p>
          )}
        </div>
      </div>

      <div className="rounded border border-line bg-panel p-2">
        <button type="button"
                className="w-full text-left text-[11px] font-semibold
                           uppercase tracking-wide text-faint"
                onClick={() => {
                  setRetrackOpen(!retrackOpen);
                  if (selRange) {
                    setRtFrom(selRange.from); setRtTo(selRange.to + 1);
                  } else if (doc.source.frames > 0) {
                    setRtFrom(0); setRtTo(doc.source.frames);
                  }
                }}>
          bounded retracking {retrackOpen ? "▾" : "▸"}</button>
        {retrackOpen && canRetrack && (
          <div className="mt-1 space-y-1">
            <div className="flex gap-2">
              <NumField label="from src" value={rtFrom}
                        onChange={setRtFrom}/>
              <NumField label="to src" value={rtTo} onChange={setRtTo}/>
              <label className="text-muted text-[11px]">dir
                <select value={rtDir}
                        onChange={(e) => setRtDir(
                          e.target.value as typeof rtDir)}
                        className="mt-0.5 block rounded border
                                   border-line bg-card px-1 py-0.5
                                   text-fg">
                  <option value="forward">forward</option>
                  <option value="backward">backward</option>
                </select></label>
            </div>
            {selRange && (
              <p className="text-[9px] text-faint">
                timeline selection {selRange.from}–{selRange.to} →
                range [{selRange.from}, {selRange.to + 1})</p>
            )}
            <button type="button"
                    data-testid="track-retrack-stage"
                    disabled={busy || rtTo <= rtFrom}
                    className="w-full rounded border border-action
                               bg-action/20 px-1 py-0.5 text-[11px]
                               text-fg disabled:opacity-40"
                    onClick={() => onAction({ type: "retrack",
                      track, from: rtFrom, to: rtTo,
                      direction: rtDir })}>
              stage retrack job</button>
          </div>
        )}
      </div>

      <div className="rounded border border-line bg-panel p-2">
        <button type="button" disabled={busy}
                data-testid="track-delete"
                className="w-full rounded border border-danger/50
                           px-1 py-0.5 text-[11px] text-danger
                           disabled:opacity-40"
                onClick={() => onAction({ type: "delete", track })}>
          delete target…</button>
      </div>
    </div>
  );
}
