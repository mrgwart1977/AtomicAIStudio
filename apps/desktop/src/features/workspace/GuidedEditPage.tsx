import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import clsx from "clsx";
import { apiFetch } from "../../api/client";
import type {
  Timeline, TimelineClip, TimelineDetail,
} from "../../api/types";
import { useApp } from "../../stores/appStore";
import type { PendingEditProposal } from "../../stores/appStore";
import { clipTlEnd, clipTlExtent, programEndFrames } from "./timelineMath";
import { PARAMS } from "./anim/animEval";
import {
  clipLocalAt, commitOp, commitUndoRedo, describeEffect,
  isStaleError, opAnimEnable, opAnimSet, opTransformSet, previewOp,
} from "./anim/animBridge";
import type { AnimOp } from "./anim/animBridge";
import { SpatialBadge } from "./anim/SpatialPanel";
import { CameraBadge, FollowBadge } from "./anim/CameraPanel";
import { PreviewPlayer } from "./preview/PreviewPlayer";

/** AVEP-1-I4 — Guided Edit workspace.
 *
 * The bounded, step-by-step editing surface of the unified workspaces:
 * pick a timeline → pick a clip → step the playhead → apply one guided
 * action at a time. Every action previews first and the approval shows
 * the planner's resolved effect in plain words before it commits —
 * limited functional editing on purpose, the same governed commands
 * the Animation workspace uses. Shares the edit target (timeline /
 * clip / playhead) with Professional and Animation.
 */

export function GuidedEditPage() {
  const project = useApp((s) => s.currentProject());
  const refreshProject = useApp((s) => s.refreshProjectData);
  const selectEditTimeline = useApp((s) => s.selectEditTimeline);
  const selectEditClip = useApp((s) => s.selectEditClip);
  const storeFrame = useApp((s) => s.setEditFrame);
  // Shared edit context: seeded on mount, published on change —
  // same convention as the other two editing workspaces.
  const [selected, setSelected] = useState<string | null>(
    () => useApp.getState().editTimelineId);
  const [selClipId, setSelClipId] = useState<string | null>(
    () => useApp.getState().editClipId);
  const [editFrame, setEditFrame] = useState(
    () => useApp.getState().editFrame);
  useEffect(() => {
    selectEditTimeline(selected);
  }, [selected, selectEditTimeline]);
  useEffect(() => {
    selectEditClip(selClipId);
  }, [selClipId, selectEditClip]);
  useEffect(() => {
    /* Guarded publish — only write the store on genuine divergence
     * (a transport-driven playhead ticks every frame; an unguarded
     * echo can ping-pong into a nested-update loop). */
    if (useApp.getState().editFrame !== editFrame) storeFrame(editFrame);
  }, [editFrame, storeFrame]);
  // P1-I12 — the shared preview transport also writes the playhead;
  // mirror it back so the step-3 readout stays authoritative.
  const sharedFrame = useApp((s) => s.editFrame);
  useEffect(() => {
    setEditFrame((cur) => (cur === sharedFrame ? cur : sharedFrame));
  }, [sharedFrame]);
  // I4-Q — the compatible selection set follows the focused clip for
  // cross-workspace coherence.
  useEffect(() => {
    const st = useApp.getState();
    st.selectEditClips(selClipId ? [selClipId] : []);
  }, [selClipId]);
  const pickTimeline = (id: string | null) => {
    setSelected(id); setSelClipId(null); setEditFrame(0);
    // Deterministic fallback: the parked proposal stays in the store
    // and restores if its timeline is selected again.
    setPending(null);
  };

  const [timelines, setTimelines] = useState<Timeline[]>([]);
  const [detail, setDetail] = useState<TimelineDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // I4-Q — a staged proposal lives in the shared store so a workspace
  // switch never silently discards it; it restores when its timeline
  // is selected again (approval still applies exactly the pinned
  // preview, never a re-derived payload).
  const [pending, setPending] = useState<PendingEditProposal | null>(() => {
    const s = useApp.getState();
    return s.pendingEdit && s.pendingEdit.timelineId === s.editTimelineId
      ? s.pendingEdit : null;
  });
  const [param, setParam] = useState("pos_x");
  const [value, setValue] = useState("0");
  const [done, setDone] = useState<string | null>(null);

  // The owning track follows the focused clip.
  useEffect(() => {
    const st = useApp.getState();
    st.selectEditTrack(
      selClipId && detail
        ? detail.clips.find((c) => c.id === selClipId)?.track_id ?? null
        : null);
  }, [selClipId, detail]);
  // Publish the staged proposal into the shared store; on clear only
  // remove an envelope this timeline could own.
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

  const pid = project?.id;
  // I4-Q — late-response guards: superseded requests (project or
  // timeline switched mid-flight) never overwrite the live context.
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

  const selTl = timelines.find((t) => t.id === selected) ?? null;
  const selClip = detail?.clips.find((c) => c.id === selClipId) ?? null;
  const clipLocal = selClip ? clipLocalAt(selClip, editFrame) : 0;
  const programEnd = useMemo(
    () => (detail ? programEndFrames(detail) : 0), [detail]);
  const clips = useMemo(
    () => detail ? [...detail.clips].sort(
      (a, b) => a.start_frames - b.start_frames) : [],
    [detail]);

  async function run(commit: () => Promise<unknown>): Promise<boolean> {
    setError(null); setDone(null); setBusy(true);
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

  /** Guided = preview first, always: the planner's resolved effect is
   * shown in plain words, then Apply commits the pinned command. */
  async function stage(op: AnimOp) {
    if (!project || !detail) return;
    setError(null); setDone(null); setBusy(true);
    try {
      const proposal = await previewOp(project.id, op, detail);
      setPending({ workspace: "guided_edit", ops: [op], proposal,
        timelineId: detail.id, timelineRevision: detail.revision });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setPending(null);
    } finally { setBusy(false); }
  }

  async function applyPending() {
    if (!project || !detail || !pending) return;
    const ops = pending.ops as AnimOp[];
    const ok = await run(() => commitOp(project.id, ops[0], detail));
    if (ok) {
      setPending(null);
      setDone(`${pending.proposal.summary} — applied (r${
        detail.revision + 1}+)`);
    }
  }

  const staleError = !!error && isStaleError(error);
  const chan = selClip?.animation?.channels.find((c) => c.param === param)
    ?? null;

  if (loading) {
    return <p className="p-6 text-sm text-muted">Loading timelines…</p>;
  }

  return (
    <div className="mx-auto max-w-3xl p-6" data-testid="guided-edit-page">
      <h2 className="text-lg font-semibold">Guided Edit</h2>
      <p className="mt-1 text-xs text-muted">
        A safe, one-step-at-a-time editing surface. Every change shows
        exactly what it will do before it is applied — the same governed
        commands as the Animation workspace.
      </p>

      {error && (
        <p role="alert" className="mt-3 flex items-start gap-2 rounded border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">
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
      {done && (
        <p className="mt-3 rounded border border-teal/40 bg-teal/5 px-3 py-2 text-xs text-teal"
          data-testid="guided-done">{done}</p>
      )}

      {/* step 1 — timeline (shared selection) */}
      <section className="mt-4 rounded border border-line bg-card p-3">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-faint">
          1 · Pick a timeline
        </h3>
        {timelines.filter((t) => t.status === "active").length === 0 ? (
          <p className="mt-2 text-xs text-muted">
            No active timelines — assemble one in the Professional
            workspace first.
          </p>
        ) : (
          <div className="mt-2 flex flex-wrap gap-1">
            {timelines.filter((t) => t.status === "active").map((t) => (
              <button key={t.id} onClick={() => pickTimeline(t.id)}
                aria-pressed={selected === t.id}
                className={clsx(
                  "rounded border px-2.5 py-1 text-xs",
                  selected === t.id
                    ? "border-teal bg-teal/10 text-teal"
                    : "border-line text-muted hover:text-fg")}>
                {t.name}
              </button>
            ))}
          </div>
        )}
      </section>

      {/* step 2 — clip (shared selection) */}
      {selTl && detail && (
        <section className="mt-3 rounded border border-line bg-card p-3">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-faint">
            2 · Pick a clip
          </h3>
          {clips.length === 0 ? (
            <p className="mt-2 text-xs text-muted">
              This timeline has no clips yet.
            </p>
          ) : (
            <div className="mt-2 flex flex-wrap gap-1">
              {clips.map((c: TimelineClip) => {
                const n = c.animation?.channels.length ?? 0;
                return (
                  <button key={c.id} onClick={() => setSelClipId(c.id)}
                    aria-pressed={selClipId === c.id}
                    title={`clip ${c.id} · tl ${c.start_frames}–${clipTlEnd(c, detail)}f · ${n} animation channel(s)`}
                    className={clsx(
                      "rounded border px-2.5 py-1 text-xs",
                      selClipId === c.id
                        ? "border-teal bg-teal/10 text-teal"
                        : "border-line text-muted hover:text-fg")}>
                    {c.id.slice(-6)}
                    <span className="ml-1 text-[9px] text-faint">
                      {c.start_frames}f+{Math.round(clipTlExtent(c, detail))}
                      {n ? ` · ${n}ch` : ""}
                    </span>
                    <SpatialBadge clip={c} />
                    <CameraBadge clip={c} />
                    <FollowBadge clip={c} />
                  </button>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* step 3 — playhead */}
      {selClip && (
        <section className="mt-3 rounded border border-line bg-card p-3">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-faint">
            3 · Move the playhead
          </h3>
          <div className="mt-2 flex items-center gap-2">
            <button onClick={() => setEditFrame(editFrame - 1)}
              className="rounded border border-line px-2 py-0.5 text-xs text-muted">−1f</button>
            <input type="number" min={0} max={programEnd} value={editFrame}
              onChange={(e) => setEditFrame(Number(e.target.value) || 0)}
              aria-label="Playhead frame"
              className="w-20 rounded border border-line bg-panel px-2 py-0.5 text-xs" />
            <button onClick={() => setEditFrame(editFrame + 1)}
              className="rounded border border-line px-2 py-0.5 text-xs text-muted">+1f</button>
            <button onClick={() => setEditFrame(selClip.start_frames)}
              className="rounded border border-line px-2 py-0.5 text-xs text-muted">
              clip start
            </button>
            <span className="text-[11px] text-faint">
              timeline frame {editFrame} · clip-local {clipLocal}
              {detail != null && (clipLocal < 0
                || clipLocal >= clipTlExtent(selClip, detail))
                ? " (outside the clip)" : ""}
            </span>
          </div>
        </section>
      )}

      {/* preview — shared decoded-frame player (AVEP-P1-I12): shows
       * the committed composite at the shared playhead; pending
       * guided proposals never paint. */}
      {selTl && detail && project && (
        <section className="mt-3">
          <PreviewPlayer detail={detail} projectId={project.id} />
        </section>
      )}

      {/* step 4 — guided actions */}
      {selClip && (
        <section className="mt-3 rounded border border-line bg-card p-3">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-faint">
            4 · What do you want to change?
          </h3>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
            <label className="text-muted">Property
              <select value={param} onChange={(e) => setParam(e.target.value)}
                aria-label="Transform property"
                className="ml-1 rounded border border-line bg-panel px-2 py-1">
                {Object.keys(PARAMS).map((p) =>
                  <option key={p} value={p}>{p}</option>)}
              </select>
            </label>
            <label className="text-muted">Value
              <input type="number" step="any" value={value}
                onChange={(e) => setValue(e.target.value)}
                aria-label="Transform value"
                className="ml-1 w-24 rounded border border-line bg-panel px-2 py-1" />
            </label>
          </div>
          <div className="mt-2 flex flex-wrap gap-1">
            <button disabled={busy || !Number.isFinite(Number(value))}
              onClick={() => void stage(
                opTransformSet(selClip.id, { [param]: Number(value) }))}
              className="rounded border border-line px-2.5 py-1 text-xs text-muted hover:text-teal disabled:opacity-40">
              Set the {param} value…
            </button>
            <button disabled={busy || clipLocal < 0 ||
                !Number.isFinite(Number(value))}
              onClick={() => void stage(opAnimSet(selClip.id, {
                param, frame: clipLocal, value: Number(value),
                interp: "linear" }))}
              title={clipLocal < 0
                ? "move the playhead onto the clip first"
                : `add a ${param} keyframe at clip-local ${clipLocal}`}
              className="rounded border border-line px-2.5 py-1 text-xs text-muted hover:text-teal disabled:opacity-40">
              Keyframe {param} at the playhead…
            </button>
            {chan && (
              <button disabled={busy}
                onClick={() => void stage(opAnimEnable(selClip.id, {
                  channelId: chan.id, enabled: !chan.enabled }))}
                className="rounded border border-line px-2.5 py-1 text-xs text-muted hover:text-teal disabled:opacity-40">
                {chan.enabled
                  ? `Turn the ${param} channel off…`
                  : `Turn the ${param} channel on…`}
              </button>
            )}
            <span className="mx-1 border-l border-line" />
            <button disabled={busy || !detail?.undo_label}
              onClick={() => void run(() =>
                commitUndoRedo(project!.id, detail!, "undo"))}
              title={detail?.undo_label
                ? `Undo: ${detail.undo_label}` : "Nothing to undo"}
              className="rounded border border-line px-2.5 py-1 text-xs text-muted hover:text-fg disabled:opacity-40">
              Undo
            </button>
            <button disabled={busy || !detail?.redo_label}
              onClick={() => void run(() =>
                commitUndoRedo(project!.id, detail!, "redo"))}
              title={detail?.redo_label
                ? `Redo: ${detail.redo_label}` : "Nothing to redo"}
              className="rounded border border-line px-2.5 py-1 text-xs text-muted hover:text-fg disabled:opacity-40">
              Redo
            </button>
          </div>
          {chan && (
            <p className="mt-2 text-[11px] text-faint">
              {param}: {chan.enabled
                ? `${chan.keys.length} keyframe(s) — the channel is on`
                : "channel off — the static value applies"}
              {chan.static_value !== null
                ? ` · static ${chan.static_value}` : ""}
            </p>
          )}
        </section>
      )}

      {/* approval — plain-words effect from the planner */}
      {pending && (
        <section className="mt-3 rounded border border-teal/50 bg-teal/5 p-3"
          data-testid="guided-pending">
          <h3 className="text-xs font-semibold text-teal">
            {pending.proposal.summary}
          </h3>
          {pending.workspace !== "guided_edit" && (
            <p className="mt-0.5 text-[10px] text-faint">
              Staged in {pending.workspace === "animation"
                ? "the Animation workspace" : pending.workspace} —
              preserved across the workspace switch; approval applies
              the same pinned proposal.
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
              className="rounded bg-action px-3 py-1 text-xs text-ink disabled:opacity-40">
              Apply
            </button>
            <button disabled={busy} onClick={() => setPending(null)}
              className="rounded border border-line px-3 py-1 text-xs text-muted">
              Cancel
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
