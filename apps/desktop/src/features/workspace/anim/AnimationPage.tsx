import {
  useCallback, useEffect, useMemo, useRef, useState,
} from "react";
import clsx from "clsx";
import { apiFetch } from "../../../api/client";
import type {
  AnimChannelRow, Timeline, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";
import type { PendingEditProposal } from "../../../stores/appStore";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import {
  clipTlEnd, clipTlExtent, laneClips, programEndFrames,
} from "../timelineMath";
import { INTERP_MODES, PARAMS } from "./animEval";
import type { AnimOp } from "./animBridge";
import {
  BATCH_MAX_OPS, clipLocalAt, commitBatch, commitOp,
  commitUndoRedo, describeEffect, EDITABLE_DOMAINS,
  evaluatedParams, isStaleError, opAnimDelete,
  opAnimEnable, opAnimInterp, opAnimMove, opAnimReset, opAnimSet,
  previewBatch, previewOp,
} from "./animBridge";
import { AnimLanes, type KeyRef } from "./AnimLanes";
import { AnimGraph } from "./AnimGraph";
import { GraphKeyPanel } from "./GraphKeyPanel";
import { AnimOpsPanel } from "./AnimOpsPanel";
import { PresetLibrary } from "./PresetLibrary";
import { SpatialPanel } from "./SpatialPanel";
import { CameraPanel } from "./CameraPanel";
import { TrackPanel } from "./TrackPanel";
import { MaskPanel } from "./MaskPanel";
import { TransformInspector } from "./TransformInspector";
import { PreviewPlayer } from "../preview/PreviewPlayer";

/** AVEP-1-I4 — Animation workspace.
 *
 * The keyframe/channel editing surface of the unified editing
 * workspaces (Guided Edit / Professional / Animation). Reads the
 * authoritative persisted animation state off each clip
 * (clip.animation — anim_channels rows) and mutates it ONLY through
 * the nine governed commands via preview → commit; the revision pin
 * (expected_timeline) rides every commit, and destructive changes are
 * staged through a proposal panel that shows the planner's resolved
 * effects verbatim. Shares the edit target (timeline / clip /
 * playhead) with the other workspaces via the app store.
 */

const DOMAIN_LABEL: Record<string, string> = {
  clip_local: "clip-local",
  source_content: "source",
  composition: "composition",
  normalized: "normalized",
};

const fmtNum = (v: number): string =>
  `${Math.round(v * 1000) / 1000}`;

/** Displayed coordinate of a key in the channel's own editing domain:
 * clip-local frame for clip_local channels, absolute source frame for
 * source_content channels. */
const keyCoord = (ch: AnimChannelRow,
                  storedFrame: number): number | null => {
  if (ch.time_domain === "clip_local") {
    return storedFrame + ch.origin_tl_frames;
  }
  if (ch.time_domain === "source_content") return storedFrame;
  return null;
};

export function AnimationPage() {
  const project = useApp((s) => s.currentProject());
  const refreshProject = useApp((s) => s.refreshProjectData);
  const selectEditTimeline = useApp((s) => s.selectEditTimeline);
  const selectEditClip = useApp((s) => s.selectEditClip);
  const storeFrame = useApp((s) => s.setEditFrame);
  const setTab = useApp((s) => s.setWorkspaceTab);
  // Shared edit context: seeded on mount from the store (a workspace
  // switch carries the same timeline/clip/playhead), published on
  // change — same convention as the professional surface.
  const [selected, setSelected] = useState<string | null>(
    () => useApp.getState().editTimelineId);
  const [selClipId, setSelClipId] = useState<string | null>(
    () => useApp.getState().editClipId);
  const [editFrame, setEditFrame] = useState(
    () => useApp.getState().editFrame);
  const [selClipIds, setSelClipIds] = useState<string[]>(() => {
    const s = useApp.getState();
    return s.editClipIds.length ? s.editClipIds
      : s.editClipId ? [s.editClipId] : [];
  });
  const [selTrackId, setSelTrackId] = useState<string | null>(
    () => useApp.getState().editTrackId);
  useEffect(() => {
    selectEditTimeline(selected);
  }, [selected, selectEditTimeline]);
  useEffect(() => {
    selectEditClip(selClipId);
  }, [selClipId, selectEditClip]);
  useEffect(() => {
    storeFrame(editFrame);
  }, [editFrame, storeFrame]);
  // P1-I12 — the shared preview transport also writes the playhead;
  // mirror it back so the scrub row stays authoritative.
  const sharedFrame = useApp((s) => s.editFrame);
  useEffect(() => { setEditFrame(sharedFrame); }, [sharedFrame]);
  useEffect(() => {
    useApp.getState().selectEditClips(selClipIds);
  }, [selClipIds]);
  useEffect(() => {
    useApp.getState().selectEditTrack(selTrackId);
  }, [selTrackId]);
  /** Pick another timeline: downstream targets invalidate
   * deterministically (the store action clears them too, but the
   * local mirror must not lag a render behind). */
  const pickTimeline = (id: string | null) => {
    setSelected(id); setSelClipId(null); setSelClipIds([]);
    setSelTrackId(null); setSelKey(null); setSelKeys([]);
    setEditFrame(0);
    // Deterministic fallback on timeline switch: the local staged
    // views reset; the parked envelopes stay in the store and restore
    // if the user returns to their timeline.
    setPending(null); setQueue([]);
  };
  /** Clip pick. Plain click = focused single selection; ctrl/cmd-click
   * toggles set membership (compatible multi-selection — the focused
   * clip stays last-clicked). The owning track follows the clip. */
  const pickClip = (id: string | null, additive = false) => {
    setSelClipId(id); setSelKey(null); setSelKeys([]);
    setSelClipIds((cur) => (id === null ? [] : additive
      ? (cur.includes(id) ? cur.filter((c) => c !== id) : [...cur, id])
      : [id]));
    if (id !== null && !additive) {
      setSelTrackId(
        detail?.clips.find((c) => c.id === id)?.track_id ?? null);
    }
  };
  const pickTrack = (id: string | null) => setSelTrackId(id);

  const [timelines, setTimelines] = useState<Timeline[]>([]);
  const [detail, setDetail] = useState<TimelineDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // I4-Q — the staged proposal + batch draft live in the shared store:
  // switching workspaces never silently discards them. They seed on
  // mount and re-restore whenever their pinned timeline is selected
  // again; a proposal for ANOTHER timeline stays parked in the store.
  const [pending, setPending] = useState<PendingEditProposal | null>(() => {
    const s = useApp.getState();
    return s.pendingEdit && s.pendingEdit.timelineId === s.editTimelineId
      ? s.pendingEdit : null;
  });
  const [queue, setQueue] = useState<AnimOp[]>(() => {
    const s = useApp.getState();
    return s.editBatchDraft && s.editBatchDraft.timelineId === s.editTimelineId
      ? (s.editBatchDraft.ops as AnimOp[]) : [];
  });
  const [batchMode, setBatchMode] = useState(false);
  const [selKey, setSelKey] = useState<
    { channelId: string; keyId: string } | null>(null);
  // I5 — compatible multi-keyframe selection for the graphical lanes
  // (selKey stays the focused member for the numeric key inspector).
  const [selKeys, setSelKeys] = useState<KeyRef[]>([]);
  const [confirm, setConfirm] =
    useState<{ title: string; body: string; run: () => void } | null>(null);

  const pid = project?.id;
  // I4-Q — late-response guards: a superseded request (project or
  // timeline switched mid-flight, or an older refresh) must never
  // overwrite the live state of the current context.
  const fetchSeq = useRef({ list: 0, detail: 0 });
  const refreshList = useCallback(async () => {
    if (!pid) return;
    const p = pid;
    const seq = ++fetchSeq.current.list;
    const rows = await apiFetch<Timeline[]>(
      `/api/projects/${p}/timelines`);
    if (seq !== fetchSeq.current.list ||
        useApp.getState().currentProjectId !== p) return;
    setTimelines(rows);
  }, [pid]);
  const refreshDetail = useCallback(async () => {
    if (!pid || !selected) { setDetail(null); return; }
    const p = pid;
    const sel = selected;
    const seq = ++fetchSeq.current.detail;
    const d = await apiFetch<TimelineDetail>(
      `/api/projects/${p}/timelines/${sel}`);
    if (seq !== fetchSeq.current.detail ||
        useApp.getState().currentProjectId !== p ||
        useApp.getState().editTimelineId !== sel) return;
    setDetail(d);
  }, [pid, selected]);

  useEffect(() => {
    setLoading(true);
    refreshList()
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, [refreshList]);
  useEffect(() => {
    refreshDetail()
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [refreshDetail]);
  // Publish the staged proposal into the shared store; on clear only
  // remove an envelope this timeline could own — never another
  // timeline's parked proposal.
  useEffect(() => {
    const st = useApp.getState();
    if (pending) { st.setPendingEdit(pending); return; }
    const cur = st.pendingEdit;
    if (cur && cur.timelineId === st.editTimelineId) {
      st.setPendingEdit(null);
    }
  }, [pending]);
  useEffect(() => {
    const st = useApp.getState();
    if (!pending && st.pendingEdit &&
        st.pendingEdit.timelineId === selected) {
      setPending(st.pendingEdit);
    }
  }, [selected, pending]);
  // The batch draft is one timeline-pinned slot, keyed by the
  // timeline the user staged it on — read live from the store so a
  // switch can never clear another timeline's parked draft (deps are
  // [queue] only: the clear branch must fire on user dequeue, not on
  // selection changes, or it would erase the draft before restore).
  // The batch draft is one timeline-pinned slot, keyed by the
  // timeline the user staged it on — read live from the store. The
  // clear branch fires only on a real dequeue (non-empty → empty on
  // the owning timeline); a fresh [] produced by a timeline switch
  // must not erase the parked draft before the restore effect runs.
  const prevQueueLen = useRef(0);
  useEffect(() => {
    const st = useApp.getState();
    const owner = st.editTimelineId;
    if (queue.length && owner) {
      st.setEditBatchDraft(
        { timelineId: owner, ops: queue as Record<string, unknown>[] });
    } else if (!queue.length && prevQueueLen.current > 0 &&
               st.editBatchDraft?.timelineId === owner) {
      st.setEditBatchDraft(null);
    }
    prevQueueLen.current = queue.length;
  }, [queue]);
  useEffect(() => {
    const st = useApp.getState();
    if (!queue.length && st.editBatchDraft &&
        st.editBatchDraft.timelineId === selected) {
      setQueue(st.editBatchDraft.ops as AnimOp[]);
    }
  }, [selected]);

  // A refresh can drop the focused clip or key (remove/revert/reset).
  useEffect(() => {
    if (selClipId && detail &&
        !detail.clips.some((c) => c.id === selClipId)) {
      setSelClipId(null); setSelKey(null); setSelKeys([]);
    }
  }, [detail, selClipId, setSelClipId]);
  useEffect(() => {
    if (!detail) return;
    const alive = new Set<string>();
    for (const c of detail.clips) {
      for (const ch of c.animation?.channels ?? []) {
        for (const k of ch.keys) alive.add(k.id);
      }
    }
    if (selKey && !alive.has(selKey.keyId)) setSelKey(null);
    setSelKeys((cur) => {
      const next = cur.filter((k) => alive.has(k.keyId));
      return next.length === cur.length ? cur : next;
    });
  }, [detail, selKey]);

  const selTl = timelines.find((t) => t.id === selected) ?? null;
  const selClip = detail?.clips.find((c) => c.id === selClipId) ?? null;
  const clipLocal = selClip ? clipLocalAt(selClip, editFrame) : 0;
  const programEnd = useMemo(
    () => (detail ? programEndFrames(detail) : 0), [detail]);
  const evaluated = useMemo(
    () => (selClip && detail
      ? evaluatedParams(selClip.animation, selClip, clipLocal, detail)
      : { values: {}, unresolved: [] as string[] }),
    [selClip, detail, clipLocal]);

  async function run(commit: () => Promise<unknown>): Promise<boolean> {
    setError(null); setBusy(true);
    try {
      await commit();
      await Promise.all([refreshList(), refreshDetail(),
                         refreshProject()]);
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    } finally { setBusy(false); }
  }

  /** Non-destructive ops commit directly (same convention as the
   * professional surface's clip edits); destructive ops stage through
   * the proposal panel so the approval sees the planner's effects. */
  async function edit(op: AnimOp, { stage = false } = {}) {
    if (!project || !detail) return;
    if (batchMode) {
      // I3 bound — one atomic batch commits at most 128 ops; prevent
      // growing a queue that could never commit, don't let it fail
      // at preview time.
      if (queue.length >= BATCH_MAX_OPS) {
        setError(`Batch limit reached — one atomic batch commits at ` +
          `most ${BATCH_MAX_OPS} operations; preview or clear the ` +
          "queue first.");
        return;
      }
      setQueue((q) => [...q, op]); return;
    }
    if (stage) {
      setError(null); setBusy(true);
      try {
        const proposal = await previewOp(project.id, op, detail);
        setPending({ workspace: "animation", ops: [op], proposal,
          timelineId: detail.id, timelineRevision: detail.revision });
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally { setBusy(false); }
      return;
    }
    await run(() => commitOp(project.id, op, detail));
  }

  async function applyPending() {
    if (!project || !detail || !pending) return;
    const ops = pending.ops as AnimOp[];
    const ok = await run(() => (ops.length === 1
      ? commitOp(project.id, ops[0], detail)
      : commitBatch(project.id, ops, detail)));
    if (ok) { setPending(null); setQueue([]); }
  }

  async function previewQueue() {
    if (!project || !detail || queue.length === 0) return;
    setError(null); setBusy(true);
    try {
      const proposal = await previewBatch(project.id, queue, detail);
      setPending({ workspace: "animation", ops: queue, proposal,
        timelineId: detail.id, timelineRevision: detail.revision });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }

  /** I5 — lane gestures and multi-key edits stage as ONE governed
   * proposal: a single op previews as its own command, several as one
   * atomic anim.batch. Nothing here commits; the approval applies the
   * pinned preview. In batch mode they append to the shared queue. */
  async function stage(ops: AnimOp[]) {
    if (!project || !detail || !ops.length) return;
    if (batchMode) {
      if (queue.length + ops.length > BATCH_MAX_OPS) {
        setError(`Batch limit — the queue holds ${queue.length} op(s) ` +
          `and one atomic batch commits at most ${BATCH_MAX_OPS}; ` +
          "preview or clear it first.");
        return;
      }
      setQueue((q) => [...q, ...ops]); return;
    }
    setError(null); setBusy(true);
    try {
      const proposal = ops.length === 1
        ? await previewOp(project.id, ops[0], detail)
        : await previewBatch(project.id, ops, detail);
      setPending({ workspace: "animation", ops, proposal,
        timelineId: detail.id, timelineRevision: detail.revision });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }

  const staleError = !!error && isStaleError(error);
  const active = useMemo(
    () => timelines.filter((t) => t.status === "active"), [timelines]);

  if (loading) {
    return <p className="p-6 text-sm text-muted">Loading timelines…</p>;
  }

  return (
    <div className="flex h-full" data-testid="animation-page">
      {/* timeline list — the same shared selection the professional
          surface uses */}
      <aside className="w-60 shrink-0 border-r border-line p-3">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-faint">
          Timelines
        </h2>
        {active.length === 0 && (
          <p className="mt-3 text-xs text-muted">
            No active timelines — create one in the Professional
            workspace first.
          </p>
        )}
        <ul className="mt-2 space-y-0.5" aria-label="Timelines">
          {active.map((t) => (
            <li key={t.id}>
              <button
                onClick={() => pickTimeline(t.id)}
                aria-current={selected === t.id ? "true" : undefined}
                className={clsx(
                  "w-full rounded px-2 py-1.5 text-left text-sm",
                  selected === t.id
                    ? "bg-card text-teal"
                    : "text-muted hover:bg-panel hover:text-fg")}
              >
                {t.name}
                <span className="ml-1 text-[10px] text-faint">
                  r{t.revision}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </aside>

      <main className="min-w-0 flex-1 overflow-y-auto p-4">
        {error && (
          <p role="alert" className="mb-3 flex items-start gap-2 rounded border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">
            <span className="min-w-0 flex-1">{error}</span>
            {staleError && (
              <button
                onClick={() => {
                  setError(null);
                  refreshDetail().catch(() => {});
                }}
                className="shrink-0 rounded border border-red-400/50 px-2 py-0.5 text-[10px] text-red-200 hover:text-white"
              >Refresh timeline</button>
            )}
          </p>
        )}
        {!selTl && (
          <div className="mt-16 text-center text-sm text-muted">
            <p>Select a timeline to edit its clips' animation.</p>
          </div>
        )}
        {selTl && detail && (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold">{selTl.name}</h2>
              <span className="text-xs text-faint">
                {detail.clips.length} clip{detail.clips.length === 1 ? "" : "s"}
                {" · "}r{detail.revision}
                {selTl.status === "archived" ? " · archived" : ""}
              </span>
              <div className="ml-auto flex items-center gap-1">
                <label className="flex items-center gap-1 rounded border border-line px-2 py-1 text-[11px] text-muted">
                  <input type="checkbox" checked={batchMode}
                    onChange={(e) => { setBatchMode(e.target.checked); }}
                    data-testid="batch-toggle" />
                  queue edits as batch
                </label>
                <button disabled={busy || !detail.undo_label}
                  onClick={() => void run(() =>
                    commitUndoRedo(project!.id, detail, "undo"))}
                  title={detail.undo_label
                    ? `Undo: ${detail.undo_label}` : "Nothing to undo"}
                  className="rounded border border-line px-2 py-1 text-[11px] text-muted hover:text-fg disabled:opacity-40"
                  data-testid="anim-undo">Undo</button>
                <button disabled={busy || !detail.redo_label}
                  onClick={() => void run(() =>
                    commitUndoRedo(project!.id, detail, "redo"))}
                  title={detail.redo_label
                    ? `Redo: ${detail.redo_label}` : "Nothing to redo"}
                  className="rounded border border-line px-2 py-1 text-[11px] text-muted hover:text-fg disabled:opacity-40"
                  data-testid="anim-redo">Redo</button>
              </div>
            </div>

            {/* playhead — shared timeline-frame position */}
            <div className="mt-3 flex flex-wrap items-center gap-2 rounded border border-line bg-card px-3 py-2">
              <label className="text-[11px] text-muted">Playhead
                <input type="number" min={0} max={programEnd}
                  value={editFrame}
                  onChange={(e) =>
                    setEditFrame(Number(e.target.value) || 0)}
                  aria-label="Playhead frame"
                  className="ml-1 w-20 rounded border border-line bg-panel px-2 py-0.5 text-xs" />
              </label>
              <input type="range" min={0} max={Math.max(programEnd, 1)}
                value={Math.min(editFrame, Math.max(programEnd, 1))}
                onChange={(e) => setEditFrame(Number(e.target.value))}
                aria-label="Scrub playhead"
                className="min-w-40 flex-1 accent-teal" />
              <span className="text-[11px] text-faint">
                tl {editFrame}f{selClip
                  ? ` · clip-local ${clipLocal}f` : ""}
              </span>
            </div>

            {/* preview — shared decoded-frame player (AVEP-P1-I12):
             * committed composite at the shared playhead; staged
             * animation proposals never paint. */}
            {project && (
              <div className="mt-3">
                <PreviewPlayer detail={detail}
                  projectId={project.id} />
              </div>
            )}

            {/* clip rail — the shared clip selection */}
            <div className="mt-3 rounded border border-line bg-card p-2">
              <h3 className="text-[10px] font-semibold uppercase text-faint">
                Clips
              </h3>
              {detail.clips.length === 0 && (
                <p className="mt-1 text-xs text-muted">
                  This timeline has no clips — assemble it in the
                  Professional workspace.
                </p>
              )}
              <div className="mt-1 space-y-1" data-testid="clip-rail">
                {[...detail.tracks]
                  .sort((a, b) => a.position - b.position)
                  .map((t) => {
                    const lane = laneClips(detail.clips, t.id);
                    if (!lane.length) return null;
                    return (
                      <div key={t.id} className="flex flex-wrap items-center gap-1">
                        <button
                          onClick={() => pickTrack(t.id)}
                          aria-pressed={selTrackId === t.id}
                          title={`track ${t.name} — click to select the track`}
                          className={clsx(
                            "w-16 truncate rounded px-1 text-left text-[10px]",
                            selTrackId === t.id
                              ? "text-teal" : "text-faint hover:text-muted")}
                        >{t.name}</button>
                        {lane.map((c) => (
                          <button key={c.id}
                            onClick={(e) =>
                              pickClip(c.id, e.ctrlKey || e.metaKey)}
                            aria-pressed={selClipIds.includes(c.id)}
                            title={`${c.id} · tl ${c.start_frames}–${clipTlEnd(c, detail)}f · ctrl-click to multi-select`}
                            className={clsx(
                              "rounded border px-2 py-0.5 text-[11px]",
                              selClipId === c.id
                                ? "border-teal bg-teal/10 text-teal"
                                : selClipIds.includes(c.id)
                                  ? "border-teal/50 text-teal/80"
                                  : "border-line text-muted hover:text-fg")}
                          >
                            {c.id.slice(-6)}
                            <span className="ml-1 text-[9px] text-faint">
                              {c.start_frames}f+{Math.round(clipTlExtent(c, detail))}
                            </span>
                          </button>
                        ))}
                      </div>
                    );
                  })}
                {detail.clips.some((c) => !c.track_id) && (
                  <div className="flex flex-wrap items-center gap-1">
                    <span className="w-16 text-[10px] text-faint">untracked</span>
                    {detail.clips.filter((c) => !c.track_id).map((c) => (
                      <button key={c.id}
                        onClick={(e) =>
                          pickClip(c.id, e.ctrlKey || e.metaKey)}
                        aria-pressed={selClipIds.includes(c.id)}
                        className={clsx(
                          "rounded border px-2 py-0.5 text-[11px]",
                          selClipId === c.id
                            ? "border-teal bg-teal/10 text-teal"
                            : selClipIds.includes(c.id)
                              ? "border-teal/50 text-teal/80"
                              : "border-line text-muted hover:text-fg")}
                      >{c.id.slice(-6)}</button>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {selClip && (
              <ClipAnimator
                clip={selClip} detail={detail} clipLocal={clipLocal}
                evaluated={evaluated}
                selKey={selKey}
                selKeys={selKeys}
                onSelectKeys={(keys, focus) => {
                  setSelKeys(keys);
                  setSelKey(focus
                    ? { channelId: focus.channelId, keyId: focus.keyId }
                    : null);
                }}
                onPlayhead={setEditFrame} onIssue={setError}
                proposedOps={pending?.ops ?? []}
                busy={busy} batchMode={batchMode}
                edit={edit} stage={stage} setConfirm={setConfirm}
                onOpenProfessional={() => setTab("timeline")}
                onChanged={() => Promise.all([refreshList(),
                  refreshDetail(), refreshProject()])}
              />
            )}

            {/* batch queue */}
            {batchMode && (
              <div className="mt-3 rounded border border-teal/40 bg-teal/5 p-3"
                data-testid="batch-panel">
                <h3 className="text-xs font-semibold text-teal">
                  Queued batch ({queue.length}/{BATCH_MAX_OPS} ops — one
                  atomic commit, one undo unit)
                </h3>
                <ul className="mt-1 space-y-0.5 text-[11px] text-muted">
                  {queue.map((o, i) => (
                    <li key={i} className="flex items-center gap-2">
                      <span className="min-w-0 flex-1 truncate">
                        {String(o.op)} · {String(o.clip_id).slice(-6)}
                        {o.param ? ` · ${String(o.param)}` : ""}
                      </span>
                      <button onClick={() =>
                          setQueue((q) => q.filter((_, j) => j !== i))}
                        className="text-faint hover:text-red-300">✕</button>
                    </li>
                  ))}
                </ul>
                <div className="mt-2 flex gap-1">
                  <button disabled={busy || !queue.length}
                    onClick={() => void previewQueue()}
                    className="rounded bg-action px-2 py-1 text-[11px] text-ink disabled:opacity-40">
                    Preview batch
                  </button>
                  <button onClick={() => setQueue([])}
                    className="rounded border border-line px-2 py-1 text-[11px] text-muted">
                    Clear
                  </button>
                </div>
              </div>
            )}

            {/* pending proposal — the approval sees the planner's
                resolved effects verbatim before anything commits */}
            {pending && (
              <div className="mt-3 rounded border border-amber/50 bg-amber/5 p-3"
                data-testid="anim-pending">
                <h3 className="text-xs font-semibold text-amber-200">
                  Review — {pending.proposal.summary}
                </h3>
                {pending.workspace !== "animation" && (
                  <p className="mt-0.5 text-[10px] text-faint">
                    Staged in {pending.workspace === "guided_edit"
                      ? "Guided Edit" : pending.workspace} — preserved
                    across the workspace switch; approval applies the
                    same pinned proposal.
                  </p>
                )}
                <ul className="mt-1 space-y-0.5 text-[11px] text-muted">
                  {(pending.proposal.resolved_anim?.operations ?? [])
                    .map((eff, i) => (
                      <li key={i}>
                        {describeEffect(eff)}
                        {eff.note
                          ? <span className="text-faint"> — {eff.note}</span>
                          : ""}
                      </li>
                    ))}
                </ul>
                {pending.proposal.warnings.map((w, i) => (
                  <p key={i} className="mt-1 text-[11px] text-amber-300">{w}</p>
                ))}
                <div className="mt-2 flex gap-1">
                  <button disabled={busy} onClick={() => void applyPending()}
                    className="rounded bg-action px-2.5 py-1 text-[11px] text-ink disabled:opacity-40">
                    Apply
                  </button>
                  <button disabled={busy} onClick={() => setPending(null)}
                    className="rounded border border-line px-2 py-1 text-[11px] text-muted">
                    Discard
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </main>
      <ConfirmDialog
        open={confirm !== null}
        title={confirm?.title ?? ""}
        body={confirm?.body ?? ""}
        onConfirm={() => confirm?.run()}
        onOpenChange={() => setConfirm(null)}
      />
    </div>
  );
}

/* ── selected clip: graphical lanes + inspector + channel settings ── */

function ClipAnimator({ clip, detail, clipLocal, evaluated, selKey,
  selKeys, onSelectKeys, onPlayhead, onIssue, proposedOps,
  busy, batchMode, edit, stage, setConfirm, onOpenProfessional,
  onChanged }: {
  clip: TimelineClip; detail: TimelineDetail; clipLocal: number;
  evaluated: { values: Record<string, number>; unresolved: string[] };
  selKey: { channelId: string; keyId: string } | null;
  selKeys: KeyRef[];
  onSelectKeys: (keys: KeyRef[], focus: KeyRef | null) => void;
  onPlayhead: (tlFrame: number) => void;
  onIssue: (msg: string) => void;
  proposedOps: Array<Record<string, unknown>>;
  busy: boolean; batchMode: boolean;
  edit: (op: AnimOp, opts?: { stage?: boolean }) => Promise<void>;
  stage: (ops: AnimOp[]) => Promise<void>;
  setConfirm: (c: { title: string; body: string; run: () => void } | null) => void;
  onOpenProfessional: () => void;
  onChanged: () => Promise<unknown>;
}) {
  const channels = clip.animation?.channels ?? [];
  const byParam = new Map(channels.map((ch) => [ch.param, ch]));
  const selChan = channels.find((ch) => ch.id === selKey?.channelId)
    ?? null;
  const selKeyData = selChan?.keys.find((k) => k.id === selKey?.keyId)
    ?? null;
  const extent = Math.max(1, clipTlExtent(clip, detail));
  const [keyDraft, setKeyDraft] = useState<
    { frame: string; value: string } | null>(null);
  const [replace, setReplace] = useState(false);

  /** I2 — publish the graph keyframe selection (focused key + the
   * full multi-key canonical identities) so the contextual assistant
   * can describe and act on the curve selection (presentation only). */
  useEffect(() => {
    const f = selKeys.length ? selKeys[selKeys.length - 1] : null;
    useApp.getState().setEditGraphSel(f ? {
      timelineId: detail.id, clipId: clip.id,
      channelId: f.channelId, keyId: f.keyId, param: f.param,
      count: selKeys.length,
      keys: selKeys.map((k) => ({
        channelId: k.channelId, keyId: k.keyId, param: k.param })),
    } : null);
  }, [selKeys, detail.id, clip.id]);

  useEffect(() => {
    if (selChan && selKeyData) {
      const g = keyCoord(selChan, selKeyData.frame);
      setKeyDraft({
        frame: g === null ? "" : String(Math.round(g)),
        value: String(selKeyData.value),
      });
    } else {
      setKeyDraft(null);
    }
  }, [selChan, selKeyData, clip]);

  return (
    <div className="mt-3 rounded border border-line bg-card p-3"
      data-testid="clip-animator">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold">Clip {clip.id.slice(-6)}</h3>
        <span className="text-[11px] text-faint">
          tl {clip.start_frames}–{clipTlEnd(clip, detail)}f
          {" · "}clip-local {clipLocal}f
          {clipLocal < 0 || clipLocal >= extent
            ? " · playhead outside clip" : ""}
        </span>
        <button onClick={onOpenProfessional}
          className="ml-auto rounded border border-line px-2 py-0.5 text-[10px] text-muted hover:text-teal">
          Open in Professional
        </button>
      </div>

      {/* evaluated transform at the playhead — conformant evaluator,
          same result the backend computes */}
      <div className="mt-2 flex flex-wrap gap-2" data-testid="anim-eval">
        {Object.keys(PARAMS).map((p) => (
          <span key={p}
            className={clsx(
              "rounded border px-1.5 py-0.5 font-mono text-[10px]",
              evaluated.unresolved.includes(p)
                ? "border-amber/40 text-amber-300"
                : "border-line text-muted")}
            title={evaluated.unresolved.includes(p)
              ? "playhead maps to a non-integral source frame — " +
                "the channel value is not defined here (static shown)"
              : `evaluated ${p} at clip-local ${clipLocal}`}>
            {p} {evaluated.values[p] !== undefined
              ? fmtNum(evaluated.values[p]) : "—"}
          </span>
        ))}
      </div>

      {/* I5 — interactive graphical lanes: shared ruler/playhead,
          zoom/scroll, draggable keyframe markers with deterministic
          snapping, single + multi selection, and retained hidden keys.
          Gestures stage governed proposals — nothing commits raw. */}
      <AnimLanes clip={clip} detail={detail} clipLocal={clipLocal}
        extent={extent} selKeys={selKeys} onSelectKeys={onSelectKeys}
        onPlayhead={onPlayhead} onStage={stage} busy={busy}
        onIssue={onIssue}
        evaluatedValue={(p) => evaluated.values[p]} />

      {/* I2 — professional curve graph: value-versus-time per
          unit-family lane, canonical resolved geometry, tangent
          handles, marquee + 2D key editing. Same shared selection,
          playhead and governed staging — transient gestures only. */}
      <AnimGraph clip={clip} detail={detail} clipLocal={clipLocal}
        extent={extent} selKeys={selKeys} onSelectKeys={onSelectKeys}
        onPlayhead={onPlayhead} onStage={stage} busy={busy}
        onIssue={onIssue}
        evaluatedValue={(p) => evaluated.values[p]}
        proposedOps={proposedOps} />

      {/* AVEP-2-I3 — advanced keyframe operations: scale / reverse /
          stagger / distribute / ripple / clipboard, all staged through
          the same governed preview → approval → commit path. */}
      <AnimOpsPanel clip={clip} detail={detail} selKeys={selKeys}
        clipLocal={clipLocal} busy={busy} stage={stage} />

      {/* AVEP-2-I4 — reusable preset library: browse/search/favorite,
          guided apply + professional parameters, capture of selected
          canonical animation — all staged through the same governed
          preview → approval → commit path. */}
      <PresetLibrary clip={clip}
        clipLocal={clipLocal} busy={busy} stage={stage} />

      {/* AVEP-3-I1 — canonical spatial motion: bounded governed
          path/binding controls + honest enabled-refusal status. The
          graphical editor remains AVEP-3-I2. */}
      <SpatialPanel clip={clip} detail={detail} clipLocal={clipLocal}
        busy={busy} onChanged={onChanged} />

      {/* AVEP-3-I3 — the 2D composition-space virtual camera:
          governed library + inspector + schematic interactive
          viewport + shot/fallback assignment. An enabled committed
          camera renders in export; preview draws without applying
          it — surfaced, never hidden. */}
      <CameraPanel clip={clip} detail={detail} clipLocal={clipLocal}
        busy={busy} onChanged={onChanged} />

      {/* AVEP-4-I1 — canonical governed tracking: atomic-track/v1
          targets on the clip's pinned source, tracked offline by a
          lane-serialized job whose proposal is committed only by an
          explicit results-apply. Corrections are user authority; the
          evaluation shown is authoring evaluation, never rendered
          output. */}
      <TrackPanel clip={clip} detail={detail} clipLocal={clipLocal}
        busy={busy} onChanged={onChanged} />

      {/* AVEP-4-I2 — canonical governed masking: the clip's ordered
          maskstack/v1 in source coordinate space — shape/property/
          keyframe/binding controls + an honest coordinate-space
          geometry canvas. Enabled members apply to the clip's alpha
          in export; evaluations shown are authoring evaluation. */}
      <MaskPanel clip={clip} detail={detail} clipLocal={clipLocal}
        busy={busy} onChanged={onChanged} />

      {selChan && selKeyData && (
        <GraphKeyPanel clip={clip} detail={detail}
          channel={selChan} keyRow={selKeyData}
          pending={proposedOps.some(
            (o) => o.key_id === selKeyData.id)}
          busy={busy} edit={edit} stage={stage} onIssue={onIssue} />
      )}

      {/* I5 — the transform inspector: all eight canonical params
          with units, linked scale, statics, key insertion and the
          static/animated/disabled/evaluated/proposed state chips. */}
      <TransformInspector clip={clip} detail={detail}
        clipLocal={clipLocal} extent={extent} evaluated={evaluated}
        proposedOps={proposedOps} busy={busy} edit={edit} />

      {/* channel settings — enable/reset/remove (per-parameter values
          and keys live in the inspector + graphical lanes above) */}
      <div className="mt-3 space-y-1" data-testid="anim-lanes">
        {Object.keys(PARAMS).map((param) => {
          const ch = byParam.get(param) ?? null;
          return (
            <ChannelLane key={param} param={param} ch={ch} clip={clip}
              busy={busy} edit={edit} setConfirm={setConfirm} />
          );
        })}
      </div>

      {/* keyframe inspector */}
      {selChan && selKeyData && keyDraft && (
        <div className="mt-3 rounded border border-teal/40 bg-panel p-2"
          data-testid="key-inspector">
          <h4 className="text-[11px] font-semibold text-teal">
            Keyframe — {selChan.param}
            {" · "}{DOMAIN_LABEL[selChan.time_domain] ??
              selChan.time_domain} domain
          </h4>
          <div className="mt-1.5 flex flex-wrap items-end gap-2 text-[11px]">
            <label className="text-muted">
              {selChan.time_domain === "source_content"
                ? "Source frame" : "Clip-local frame"}
              <input type="number" value={keyDraft.frame}
                onChange={(e) => setKeyDraft({
                  ...keyDraft, frame: e.target.value })}
                aria-label="Keyframe frame"
                className="ml-1 w-20 rounded border border-line bg-card px-2 py-0.5" />
            </label>
            <label className="text-muted">Value
              <input type="number" step="any" value={keyDraft.value}
                onChange={(e) => setKeyDraft({
                  ...keyDraft, value: e.target.value })}
                aria-label="Keyframe value"
                className="ml-1 w-24 rounded border border-line bg-card px-2 py-0.5" />
            </label>
            <label className="text-muted">Interp
              <select value={selKeyData.interp}
                onChange={(e) => void edit(opAnimInterp(clip.id, {
                  channelId: selChan.id, keyId: selKeyData.id,
                  interp: e.target.value }))}
                aria-label="Keyframe interpolation"
                className="ml-1 rounded border border-line bg-card px-2 py-0.5">
                {INTERP_MODES.map((m) =>
                  <option key={m} value={m}>{m}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-1 text-faint">
              <input type="checkbox" checked={replace}
                onChange={(e) => setReplace(e.target.checked)} />
              displace on collision
            </label>
          </div>
          <div className="mt-1.5 flex gap-1">
            <button disabled={busy}
              onClick={() => {
                const f = Number(keyDraft.frame);
                const v = Number(keyDraft.value);
                if (!Number.isInteger(f) || !Number.isFinite(v)) return;
                void edit(selChan.time_domain === "source_content"
                  ? opAnimMove(clip.id, {
                      channelId: selChan.id, keyId: selKeyData.id,
                      frame: f, value: v, replace })
                  : opAnimMove(clip.id, {
                      channelId: selChan.id, keyId: selKeyData.id,
                      frame: f, frameDomain: "clip_local",
                      value: v, replace }));
              }}
              className="rounded bg-action px-2 py-0.5 text-[11px] text-ink disabled:opacity-40">
              {batchMode ? "Queue move" : "Move / update"}
            </button>
            <button disabled={busy}
              onClick={() => void edit(opAnimSet(clip.id, {
                channelId: selChan.id, keyId: selKeyData.id,
                value: Number(keyDraft.value) }), { stage: true })}
              className="rounded border border-line px-2 py-0.5 text-[11px] text-muted disabled:opacity-40">
              Set value only…
            </button>
            <button disabled={busy}
              onClick={() => void edit(opAnimDelete(clip.id, {
                channelId: selChan.id, keyId: selKeyData.id }),
                { stage: true })}
              className="rounded border border-red-500/40 px-2 py-0.5 text-[11px] text-red-300 disabled:opacity-40">
              Delete key…
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** Channel-level settings row: the domain badge, the non-destructive
 * enable toggle and the scoped reset/remove (both staged for approval).
 * Per-parameter statics and keyframes live in the transform inspector
 * and the graphical lanes above — no duplicate entry points. */
function ChannelLane({ param, ch, clip, busy, edit, setConfirm }: {
  param: string; ch: AnimChannelRow | null; clip: TimelineClip;
  busy: boolean;
  edit: (op: AnimOp, opts?: { stage?: boolean }) => Promise<void>;
  setConfirm: (c: { title: string; body: string; run: () => void } | null) => void;
}) {
  const editable = !ch || EDITABLE_DOMAINS.has(ch.time_domain);
  return (
    <div className={clsx(
      "rounded border px-2 py-1",
      ch && ch.enabled ? "border-line" : "border-line/60",
      ch && !ch.enabled && "opacity-60")} data-testid={`lane-${param}`}>
      <div className="flex flex-wrap items-center gap-2 text-[11px]">
        <span className="w-24 font-mono text-fg">{param}</span>
        {ch ? (
          <>
            <span className="rounded border border-line px-1 text-[9px] text-faint"
              title={`time domain: ${ch.time_domain}`}>
              {DOMAIN_LABEL[ch.time_domain] ?? ch.time_domain}
            </span>
            <label className="flex items-center gap-1 text-muted"
              title={ch.enabled
                ? "channel enabled — keyframes drive the value"
                : "channel disabled — static fallback applies"}>
              <input type="checkbox" checked={ch.enabled}
                disabled={busy || !editable}
                onChange={(e) => void edit(opAnimEnable(clip.id, {
                  channelId: ch.id, enabled: e.target.checked }))}
                aria-label={`Enable ${param} channel`} />
              on
            </label>
            <span className="text-[9px] text-faint">
              {ch.keys.length} key{ch.keys.length === 1 ? "" : "s"}
            </span>
          </>
        ) : (
          <span className="text-[9px] text-faint">
            no channel — add keys in the inspector or lanes
          </span>
        )}
        {ch && editable && (
          <span className="ml-auto flex items-center gap-1">
            <button disabled={busy}
              onClick={() => setConfirm({
                title: `Reset ${param} channel`,
                body: `Clear ${ch.keys.length} keyframe(s) and reset ` +
                  "the static fallback? The channel row is kept.",
                run: () => { setConfirm(null); void edit(
                  opAnimReset(clip.id, {
                    channelId: ch.id, clearKeys: true,
                    resetStatic: true }), { stage: true }); },
              })}
              className="rounded border border-line px-1.5 py-0.5 text-[10px] text-muted hover:text-amber-300 disabled:opacity-40">
              reset…
            </button>
            <button disabled={busy}
              onClick={() => setConfirm({
                title: `Remove ${param} channel`,
                body: `Remove the ${param} channel and its ` +
                  `${ch.keys.length} keyframe(s) from this clip? ` +
                  "The parameter reverts to neutral.",
                run: () => { setConfirm(null); void edit(
                  opAnimReset(clip.id, {
                    channelId: ch.id, removeChannel: true }),
                  { stage: true }); },
              })}
              className="rounded border border-red-500/40 px-1.5 py-0.5 text-[10px] text-red-300 disabled:opacity-40">
              remove…
            </button>
          </span>
        )}
        {!editable && (
          <span className="text-[9px] text-amber-300/80"
            title={`${ch?.time_domain} is a reserved time domain — ` +
              "stored keys are preserved verbatim but not editable"}>
            reserved — read-only
          </span>
        )}
      </div>
    </div>
  );
}
