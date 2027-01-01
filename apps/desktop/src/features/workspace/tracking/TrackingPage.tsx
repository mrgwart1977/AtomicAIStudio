/** AVEP-4-I4 — the unified professional tracking workspace
 * (ARCH-B: shares the existing canonical track/mask/camera/UCC
 * authority — no parallel implementation).
 *
 * One workspace: clip+target navigation, the verified source-frame
 * observation canvas, per-target observation timelines, context
 * inspector, bounded correction/retracking, run review, integrated
 * masking + tracking-assisted camera regions, governed undo/redo
 * journal — all bound to the SAME committed authority the other
 * surfaces use. Selection and playhead are the shared edit* fields,
 * so the workspace participates in the workspace-switch contract.
 *
 * Nothing here commits directly: every mutation stages a governed
 * preview → the proposal card → approval → commit. Engine output
 * arrives only through job proposals + governed apply.
 */
import { useCallback, useEffect, useMemo, useRef, useState }
  from "react";
import { apiFetch, listAssetVersions, listCameras,
         listProjectCommands, listTracks, redoCommand,
         trackEvalAt, trackEvalRange, undoCommand }
  from "../../../api/client";
import type {
  CameraRow, CommandJournalEntry, CommandProposal,
  Timeline, TimelineDetail, TrackObsKind,
  TrackingObservation, TrackingTrackRow,
} from "../../../api/types";
import { useApp, type PendingTrackingProposal }
  from "../../../stores/appStore";
import {
  commitTrack, createTrackPayload, deleteTrackPayload,
  duplicateTrackPayload, opTrkCorrect, opTrkCorrectMove,
  previewTrack, trackOpsPayload,
  trackRetrackPayload, type TrackCommandType, type TrackOp,
} from "../anim/trackBridge";
import { programEnd, sourceMapping }
  from "../preview/frameMap";
import { MaskPanel } from "../anim/MaskPanel";
import { TrackCameraPanel } from "../anim/TrackCameraPanel";
import { ObsCanvas, type CanvasOverlay, type StagedGeom }
  from "./ObsCanvas";
import { ObsTimeline, type ObsRow } from "./ObsTimeline";
import { TrackNav } from "./TrackNav";
import { TrackInspector, type InspectorAction } from "./TrackInspector";
import { RunReview } from "./RunReview";
import {
  correctionFrames, lostIntervals, lowConfidenceFrames, nextFrame,
  srcFrameToTl, stripWindow,
} from "./trackingMath";

const OVERLAY_CAP = 16;
const RANGE_CHUNK = 720;

export function TrackingPage() {
  const projectId = useApp((s) => s.currentProjectId) ?? "";
  const selected = useApp((s) => s.editTimelineId);
  const clipId = useApp((s) => s.editClipId);
  const editFrame = useApp((s) => s.editFrame);
  const editTrackId = useApp((s) => s.editTrackId);
  const jobs = useApp((s) => s.jobs);
  const wsFilter = useApp((s) => s.trackingWsFilter);
  const setWsFilter = useApp((s) => s.setTrackingWsFilter);
  const selectTimeline = useApp((s) => s.selectEditTimeline);
  const selectClip = useApp((s) => s.selectEditClip);
  const setEditFrame = useApp((s) => s.setEditFrame);
  const selectTrack = useApp((s) => s.selectEditTrack);

  const [timelines, setTimelines] = useState<Timeline[]>([]);
  const [detail, setDetail] = useState<TimelineDetail | null>(null);
  const [tracks, setTracks] = useState<TrackingTrackRow[] | null>(null);
  const [srcDims, setSrcDims] = useState<
    { w: number; h: number; frames: number } | null>(null);
  const [cameras, setCameras] = useState<CameraRow[]>([]);
  const [camId, setCamId] = useState<string | null>(null);
  const [overlayOff, setOverlayOff] = useState<Set<string>>(new Set());
  const [evalObs, setEvalObs] =
    useState<Map<string, TrackingObservation | null>>(new Map());
  const [rangeRows, setRangeRows] =
    useState<Map<string, TrackingObservation[]>>(new Map());
  const [stagedGeom, setStagedGeom] = useState<StagedGeom | null>(null);
  const [pending, setPending] =
    useState<PendingTrackingProposal | null>(() => {
      const s = useApp.getState();
      return s.pendingTrackingEdit
        && s.pendingTrackingEdit.timelineId === s.editTimelineId
        ? s.pendingTrackingEdit : null;
    });
  const [confirmDel, setConfirmDel] = useState<
    { track: TrackingTrackRow; proposal: CommandProposal } | null>(null);
  const [runRequest, setRunRequest] = useState<
    { command: "track.run" | "track.retrack";
      payload: Record<string, unknown>;
      proposal: CommandProposal } | null>(null);
  const [applyProposal, setApplyProposal] =
    useState<CommandProposal | null>(null);
  const [selRange, setSelRange] =
    useState<{ from: number; to: number } | null>(null);
  const [createMode, setCreateMode] = useState(false);
  const [journal, setJournal] =
    useState<CommandJournalEntry[] | null>(null);
  const [journalOpen, setJournalOpen] = useState(false);
  const [lowerOpen, setLowerOpen] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const seq = useRef({ list: 0, detail: 0, tracks: 0, evals: 0,
    ranges: 0 });

  /* ── data loading (late-response guarded) ── */
  const refreshList = useCallback(async () => {
    if (!projectId) return;
    const p = projectId;
    const s = ++seq.current.list;
    const rows = await apiFetch<Timeline[]>(
      `/api/projects/${p}/timelines`);
    if (s !== seq.current.list
        || useApp.getState().currentProjectId !== p) return;
    setTimelines(rows);
    if (!useApp.getState().editTimelineId && rows.length) {
      selectTimeline(rows[0].id);
    }
  }, [projectId, selectTimeline]);

  const refreshDetail = useCallback(async () => {
    if (!projectId || !selected) { setDetail(null); return; }
    const p = projectId, sel = selected;
    const s = ++seq.current.detail;
    const d = await apiFetch<TimelineDetail>(
      `/api/projects/${p}/timelines/${sel}`);
    if (s !== seq.current.detail
        || useApp.getState().currentProjectId !== p
        || useApp.getState().editTimelineId !== sel) return;
    setDetail(d);
  }, [projectId, selected]);

  const refreshTracks = useCallback(async () => {
    if (!projectId) return;
    const p = projectId;
    const s = ++seq.current.tracks;
    const rows = await listTracks(p);
    if (s !== seq.current.tracks
        || useApp.getState().currentProjectId !== p) return;
    setTracks(rows);
    const cams = await listCameras(p).catch(() => [] as CameraRow[]);
    if (s === seq.current.tracks) setCameras(cams);
  }, [projectId]);

  const refreshJournal = useCallback(async () => {
    if (!projectId) return;
    try {
      setJournal(await listProjectCommands(projectId));
    } catch { setJournal(null); }
  }, [projectId]);

  const refresh = useCallback(async () => {
    await Promise.all([refreshDetail(), refreshTracks(),
                       refreshJournal()]);
  }, [refreshDetail, refreshTracks, refreshJournal]);

  useEffect(() => {
    refreshList().catch((e) =>
      setError(e instanceof Error ? e.message : String(e)));
  }, [refreshList]);
  useEffect(() => {
    refresh().catch((e) =>
      setError(e instanceof Error ? e.message : String(e)));
  }, [refresh]);

  /* picture clips on visible lanes */
  const clips = useMemo(() => (detail?.clips ?? []).filter((c) => {
    const t = detail!.tracks.find((x) => x.id === c.track_id);
    return t && t.visible && t.kind !== "audio";
  }), [detail]);
  const clip = useMemo(() => {
    if (!detail) return null;
    const want = clips.find((c) => c.id === clipId) ?? clips[0] ?? null;
    return want;
  }, [detail, clips, clipId]);

  /* publish the resolved focused clip into the shared selection */
  useEffect(() => {
    if (clip && clip.id !== clipId) selectClip(clip.id);
  }, [clip, clipId, selectClip]);

  /* source dims from the pinned version's probe */
  useEffect(() => {
    if (!projectId || !clip) { setSrcDims(null); return; }
    let stale = false;
    listAssetVersions(projectId, clip.source_asset_id)
      .then((vs) => {
        if (stale) return;
        const v = vs.find((x) => x.id === clip.source_version_id)
          ?? vs[vs.length - 1];
        const p = v?.media_json?.probe;
        if (p?.width && p?.height) {
          setSrcDims({ w: Number(p.width), h: Number(p.height),
                       frames: Number(p.frames ?? 0) });
        }
      })
      .catch(() => { if (!stale) setSrcDims(null); });
    return () => { stale = true; };
  }, [projectId, clip?.source_asset_id, clip?.source_version_id]);

  const track = tracks?.find((t) => t.id === editTrackId) ?? null;

  /* src frame presented at the playhead (exact occupancy mapping). */
  const sm = useMemo(() => (clip && detail
    ? sourceMapping(clip, detail, editFrame) : null),
    [clip, detail, editFrame]);
  const srcFrame = sm?.frameIdx ?? null;
  const clipLocal = sm?.cf ?? 0;

  const overlayOn = useCallback(
    (id: string) => !overlayOff.has(id), [overlayOff]);
  const toggleOverlay = useCallback((id: string) => {
    setOverlayOff((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id); else n.add(id);
      return n;
    });
  }, []);

  /* Overlays: clip-bound targets + targets sharing this pinned
   * source (multi-clip targets address the same source geometry). */
  const overlayTracks = useMemo(() => (tracks ?? []).filter((t) =>
    clip && (t.clip_id === clip.id
             || t.source_asset_id === clip.source_asset_id)
    && (!wsFilter?.enabledOnly || t.enabled)),
    [tracks, clip, wsFilter?.enabledOnly]);

  /* evaluated observation per overlay track at the playhead source
   * frame — authoritative stored/eval rows, bounded. */
  useEffect(() => {
    if (!projectId || srcFrame === null || !overlayTracks.length) {
      setEvalObs(new Map()); return;
    }
    const p = projectId, f = srcFrame;
    const s = ++seq.current.evals;
    const want = overlayTracks.slice(0, OVERLAY_CAP);
    void Promise.all(want.map(async (t) => {
      try {
        const r = await trackEvalAt(p, t.id, f);
        return [t.id, r.observation] as const;
      } catch { return [t.id, null] as const; }
    })).then((rows) => {
      if (s === seq.current.evals) setEvalObs(new Map(rows));
    });
  }, [projectId, srcFrame, overlayTracks]);

  /* windowed eval-range rows for the observation strips */
  const stripWin = useMemo(() => {
    const frames = srcDims?.frames ?? clip?.src_frames ?? 0;
    return stripWindow(srcFrame ?? 0, frames, 90);
  }, [srcFrame, srcDims?.frames, clip?.src_frames]);
  useEffect(() => {
    if (!projectId || !overlayTracks.length) {
      setRangeRows(new Map()); return;
    }
    const p = projectId, w = stripWin;
    const s = ++seq.current.ranges;
    const want = overlayTracks.slice(0, OVERLAY_CAP);
    void Promise.all(want.map(async (t) => {
      const all: TrackingObservation[] = [];
      for (let f = w.from; f <= w.to; f += RANGE_CHUNK) {
        try {
          const r = await trackEvalRange(p, t.id, f,
            Math.min(w.to + 1, f + RANGE_CHUNK));
          all.push(...r.observations);
        } catch { /* range rows are best-effort */ }
      }
      return [t.id, all] as const;
    })).then((rows) => {
      if (s === seq.current.ranges) setRangeRows(new Map(rows));
    });
  }, [projectId, overlayTracks, stripWin]);

  const overlays: CanvasOverlay[] = useMemo(() =>
    overlayTracks
      .map((t) => ({ track: t, obs: evalObs.get(t.id) }))
      .filter((x) => x.obs) as CanvasOverlay[],
    [overlayTracks, evalObs]);

  const obsRows: ObsRow[] = useMemo(() => overlayTracks.map((t) => ({
    track: t,
    obs: rangeRows.get(t.id) ?? t.doc.observations,
  })), [overlayTracks, rangeRows]);

  /* proposal envelope — preserved across workspace switches. */
  useEffect(() => {
    const st = useApp.getState();
    if (pending) { st.setPendingTrackingEdit(pending); return; }
    const cur = st.pendingTrackingEdit;
    if (cur && cur.timelineId === st.editTimelineId) {
      st.setPendingTrackingEdit(null);
    }
  }, [pending]);
  useEffect(() => {
    const st = useApp.getState();
    if (!pending && st.pendingTrackingEdit
        && st.pendingTrackingEdit.timelineId === selected) {
      setPending(st.pendingTrackingEdit);
    }
  }, [selected, pending]);
  /* a parked proposal for ANOTHER timeline must never apply here */
  const pendingHere = pending && pending.timelineId === selected
    ? pending : null;

  /* ── governed staging ── */
  const stage = useCallback(async (
    label: string, command: PendingTrackingProposal["command"],
    payload: Record<string, unknown>,
  ) => {
    if (!projectId || !selected || !clip) return;
    setError(null); setBusy(true);
    try {
      const proposal = command.startsWith("mask.")
        ? await (await import("../anim/maskBridge")).previewMask(
            projectId, command as "mask.create" | "mask.ops", payload)
        : command.startsWith("trackcamera.")
          ? await (await import("../anim/trackCameraBridge"))
              .previewBinding(projectId,
                command as "trackcamera.create" | "trackcamera.ops",
                payload)
          : await previewTrack(projectId,
              command as TrackCommandType, payload);
      setPending({ workspace: "tracking", label, command, payload,
        proposal, timelineId: selected, clipId: clip.id });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }, [projectId, selected, clip]);

  const applyPending = useCallback(async () => {
    if (!projectId || !pendingHere) return;
    setBusy(true); setError(null);
    try {
      if (pendingHere.command.startsWith("mask.")) {
        const { commitMask } = await import("../anim/maskBridge");
        await commitMask(projectId,
          pendingHere.command as "mask.create" | "mask.ops",
          pendingHere.payload);
      } else if (pendingHere.command.startsWith("trackcamera.")) {
        const { commitBinding } =
          await import("../anim/trackCameraBridge");
        await commitBinding(projectId,
          pendingHere.command as
            "trackcamera.create" | "trackcamera.ops",
          pendingHere.payload);
      } else {
        await commitTrack(projectId,
          pendingHere.command as TrackCommandType,
          pendingHere.payload);
      }
      setPending(null); setStagedGeom(null);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }, [projectId, pendingHere, refresh]);

  const onStageCorrection = useCallback(async (g: StagedGeom) => {
    const t = tracks?.find((x) => x.id === g.trackId);
    if (!t || !clip) return;
    const op: TrackOp = g.correctionId
      ? opTrkCorrectMove({ correctionId: g.correctionId,
          point: g.point, rect: g.rect })
      : opTrkCorrect({ frame: g.frame,
          point: g.point, rect: g.rect });
    setStagedGeom(g);
    await stage(
      `${g.correctionId ? "move correction" : "correction"} ` +
      `@${g.frame}`, "track.ops",
      trackOpsPayload({ trackId: t.id, ops: [op],
        expectedTrackRevision: t.revision }));
  }, [tracks, clip, stage]);

  const onAction = useCallback(async (a: InspectorAction) => {
    if (!projectId || !clip || !selected) return;
    if (a.type === "create") {
      const cx = srcDims ? Math.round(srcDims.w / 2) : 0;
      const cy = srcDims ? Math.round(srcDims.h / 2) : 0;
      const anchor = a.kind === "point"
        ? { frame: srcFrame ?? 0, point: [cx, cy] }
        : { frame: srcFrame ?? 0,
            rect: [Math.round(cx / 2), Math.round(cy / 2),
                   Math.max(2, cx), Math.max(2, cy)] };
      await stage(`create target '${a.name || "target"}'`,
        "track.create", createTrackPayload({
          kind: a.kind,
          sourceAssetId: clip.source_asset_id,
          clipId: clip.id, timelineId: selected,
          anchor: anchor as { frame: number }
            & Record<string, unknown>,
          ...(a.name ? { name: a.name } : {}) }));
      return;
    }
    if (a.type === "ops") {
      await stage(a.label, "track.ops", trackOpsPayload({
        trackId: a.track.id, ops: a.ops,
        expectedTrackRevision: a.track.revision }));
      return;
    }
    if (a.type === "duplicate") {
      await stage(`duplicate '${a.track.name}'`, "track.duplicate",
        duplicateTrackPayload(a.track.id, a.name));
      return;
    }
    if (a.type === "retrack") {
      setError(null); setBusy(true);
      try {
        const payload = trackRetrackPayload({
          trackId: a.track.id, fromFrame: a.from, toFrame: a.to,
          direction: a.direction,
          expectedTrackRevision: a.track.revision });
        const proposal = await previewTrack(projectId,
          "track.retrack", payload);
        setRunRequest({ command: "track.retrack", payload, proposal });
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally { setBusy(false); }
      return;
    }
    if (a.type === "delete") {
      setError(null); setBusy(true);
      try {
        const proposal = await previewTrack(projectId, "track.delete",
          deleteTrackPayload(a.track.id, a.track.revision));
        setConfirmDel({ track: a.track, proposal });
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally { setBusy(false); }
    }
  }, [projectId, clip, selected, srcDims, srcFrame, stage]);

  /* nav helpers — exact src→tl mapping via the focused clip */
  const navToSrc = useCallback((f: number) => {
    if (!clip || !detail) return;
    const n = srcFrameToTl(clip, detail, f);
    if (n !== null) setEditFrame(n);
  }, [clip, detail, setEditFrame]);

  const allObs = useMemo(() => {
    const t = track;
    if (!t) return [] as TrackingObservation[];
    return rangeRows.get(t.id) ?? t.doc.observations;
  }, [track, rangeRows]);
  const corrFrames = useMemo(
    () => correctionFrames(allObs), [allObs]);
  const lostSpans = useMemo(() => lostIntervals(allObs), [allObs]);
  const lowConf = useMemo(() => lowConfidenceFrames(allObs,
    wsFilter?.belowConfidence ?? 0.6), [allObs, wsFilter]);

  const navLost = (dir: 1 | -1) => {
    const f = nextFrame(lostSpans.map((s) => s.from),
      srcFrame ?? 0, dir);
    if (f !== null) navToSrc(f);
  };
  const navCorr = (dir: 1 | -1) => {
    const f = nextFrame(corrFrames, srcFrame ?? 0, dir);
    if (f !== null) navToSrc(f);
  };
  const navLow = (dir: 1 | -1) => {
    const f = nextFrame(lowConf.map((x) => x.frame),
      srcFrame ?? 0, dir);
    if (f !== null) navToSrc(f);
  };

  /* governed undo/redo over the canonical command journal —
   * the tracking-domain families (track/mask/trackcamera) bounded
   * to this workspace's selected target or clip context; shared
   * surface semantics — the same journal the other workspaces
   * write through the governed command path. */
  const trackJournal = useMemo(() => (journal ?? [])
    .filter((c) => /^(track|mask|trackcamera)\./.test(
      c.command_type ?? "")
      && ((!track || JSON.stringify(c).includes(track.id))
          && (!clip || JSON.stringify(c).includes(clip.id)
              || !JSON.stringify(c).includes("clip_id"))))
    .slice(0, 10), [journal, track, clip]);

  const cam = cameras.find((c) => c.id === camId) ?? cameras[0] ?? null;
  const tlEnd = detail ? programEnd(detail) : 0;

  if (!projectId) {
    return <div className="p-4 text-sm text-muted">
      open a project to use the tracking workspace.</div>;
  }

  return (
    <div data-testid="tracking-page"
         className="flex h-full flex-col gap-2 overflow-y-auto p-2">
      {/* header strip */}
      <div className="flex items-center gap-2 text-[11px]">
        <span className="font-semibold uppercase tracking-wide
                         text-faint">tracking workspace</span>
        <select data-testid="tracking-timeline"
                className="rounded border border-line bg-card px-1.5
                           py-0.5 text-fg"
                value={selected ?? ""}
                onChange={(e) => selectTimeline(e.target.value || null)}>
          {!selected && <option value="">— timeline —</option>}
          {timelines.map((t) => (
            <option key={t.id} value={t.id}>{t.name}</option>))}
        </select>
        <span className="text-faint">playhead</span>
        <input type="number" value={editFrame}
               data-testid="tracking-playhead"
               onChange={(e) => setEditFrame(Math.max(0, Math.min(
                 tlEnd, Math.trunc(e.target.valueAsNumber || 0))))}
               className="w-16 rounded border border-line bg-card px-1
                          py-0.5 text-fg"/>
        <span className="text-faint">/ {tlEnd}</span>
        <input type="range" min={0} max={Math.max(0, tlEnd)}
               value={editFrame}
               data-testid="tracking-scrub"
               onChange={(e) => setEditFrame(Number(e.target.value))}
               className="w-40 accent-teal"/>
        <span className="text-faint">
          src frame {srcFrame ?? "—"}
          {clip ? ` · clip ${clip.id.slice(-6)}` : ""}</span>
        <div className="ml-auto flex gap-1">
          <button type="button" disabled={!track}
                  className="rounded border border-line px-1.5 text-[10px]
                             text-muted disabled:opacity-40"
                  title="previous correction"
                  onClick={() => navCorr(-1)}>◀ corr</button>
          <button type="button" disabled={!track}
                  className="rounded border border-line px-1.5 text-[10px]
                             text-muted disabled:opacity-40"
                  onClick={() => navCorr(1)}>corr ▶</button>
          <button type="button" disabled={!track}
                  className="rounded border border-line px-1.5 text-[10px]
                             text-danger disabled:opacity-40"
                  title={`${lostSpans.length} lost interval(s)`}
                  onClick={() => navLost(-1)}>◀ lost
                  ({lostSpans.length})</button>
          <button type="button" disabled={!track}
                  className="rounded border border-line px-1.5 text-[10px]
                             text-danger disabled:opacity-40"
                  onClick={() => navLost(1)}>lost ▶</button>
          <button type="button" disabled={!track || !lowConf.length}
                  className="rounded border border-line px-1.5 text-[10px]
                             text-amber disabled:opacity-40"
                  title={`${lowConf.length} low-confidence row(s)`}
                  onClick={() => navLow(1)}>low-conf ▶
                  ({lowConf.length})</button>
        </div>
      </div>

      {error && (
        <p data-testid="tracking-error"
           className="rounded border border-danger/50 bg-danger/10
                      px-2 py-1 text-[11px] text-danger">{error}</p>)}

      {/* staged governed proposal card */}
      {pendingHere && (
        <div data-testid="tracking-proposal"
             className="rounded border border-teal/40 bg-card p-2
                        text-[11px]">
          <p className="text-teal">
            {pendingHere.label} — {pendingHere.proposal.summary}</p>
          {pendingHere.proposal.warnings.map((w, i) => (
            <p key={i} className="mt-0.5 text-amber-200">⚠ {w}</p>))}
          <div className="mt-1 flex gap-2">
            <button type="button" disabled={busy}
                    data-testid="tracking-proposal-apply"
                    className="rounded bg-teal/80 px-2 py-0.5 text-ink
                               disabled:opacity-40"
                    onClick={() => void applyPending()}>
              apply</button>
            <button type="button"
                    data-testid="tracking-proposal-cancel"
                    className="rounded border border-line px-2 py-0.5
                               text-muted"
                    onClick={() => { setPending(null);
                                     setStagedGeom(null); }}>
              cancel</button>
          </div>
        </div>
      )}

      {/* delete confirmation (pins staged revision) */}
      {confirmDel && (
        <div data-testid="tracking-delete-confirm"
             className="rounded border border-danger/50 bg-card p-2
                        text-[11px]">
          <p className="text-danger">
            delete '{confirmDel.track.name}' — {confirmDel.proposal
              .summary}</p>
          {confirmDel.proposal.warnings.map((w, i) => (
            <p key={i} className="mt-0.5 text-amber-200">⚠ {w}</p>))}
          <div className="mt-1 flex gap-2">
            <button type="button" disabled={busy}
                    className="rounded bg-danger/70 px-2 py-0.5
                               text-ink disabled:opacity-40"
                    onClick={async () => {
                      setBusy(true);
                      try {
                        await commitTrack(projectId, "track.delete",
                          deleteTrackPayload(confirmDel.track.id,
                            confirmDel.track.revision));
                        setConfirmDel(null);
                        if (editTrackId === confirmDel.track.id) {
                          selectTrack(null);
                        }
                        await refresh();
                      } catch (e) {
                        setError(e instanceof Error ? e.message
                                   : String(e));
                      } finally { setBusy(false); }
                    }}>
              delete</button>
            <button type="button"
                    className="rounded border border-line px-2 py-0.5
                               text-muted"
                    onClick={() => setConfirmDel(null)}>keep</button>
          </div>
        </div>
      )}

      {/* main 3-column region */}
      <div className="grid min-h-0 flex-1 grid-cols-[200px_1fr_300px]
                      gap-2">
        <TrackNav detail={detail ?? { id: "", clips: [], tracks: [],
                    fps_num: 24, fps_den: 1 } as unknown as
                    TimelineDetail}
                  clip={clip} onSelectClip={(id) => selectClip(id)}
                  tracks={tracks ?? []}
                  selectedTrackId={editTrackId}
                  onSelectTrack={(id) => selectTrack(id)}
                  overlayOn={overlayOn} onToggleOverlay={toggleOverlay}
                  stateFilter={(wsFilter?.state
                    ?? null) as TrackObsKind | null}
                  onStateFilter={(k) => setWsFilter({ state: k,
                    enabledOnly: wsFilter?.enabledOnly ?? false,
                    belowConfidence: wsFilter?.belowConfidence ?? null })}
                  reviewFilter={wsFilter ? {
                    enabledOnly: wsFilter.enabledOnly,
                    belowConfidence: wsFilter.belowConfidence } : null}
                  onRequestCreate={() => setCreateMode(true)}/>
        <div className="flex min-h-0 flex-col gap-2">
          <div className="min-h-[180px] flex-1">
            {clip && detail ? (
              <ObsCanvas projectId={projectId} clip={clip}
                         detail={detail} tlFrame={editFrame}
                         srcDims={srcDims}
                         overlays={overlays}
                         selectedTrackId={editTrackId}
                         onSelectTrack={selectTrack}
                         onStageCorrection={(g) =>
                           void onStageCorrection(g)}
                         stagedGeom={stagedGeom}
                         overlayOn={overlayOn} busy={busy}/>
            ) : (
              <div className="flex h-full items-center justify-center
                              rounded border border-line text-sm
                              text-faint">
                {detail
                  ? "no picture clips on this timeline"
                  : "pick a timeline to load the observation canvas"}
              </div>
            )}
          </div>
          {clip && detail && (
            <ObsTimeline detail={detail} clip={clip}
                         srcFrames={srcDims?.frames
                           ?? clip.src_frames}
                         rows={obsRows} srcFrame={srcFrame}
                         selectedTrackId={editTrackId}
                         onSelectTrack={selectTrack}
                         onNavigate={setEditFrame}
                         stateFilter={(wsFilter?.state
                           ?? null) as TrackObsKind | null}
                         selRange={selRange}
                         onSelRange={setSelRange}/>
          )}
        </div>
        <div className="flex min-h-0 flex-col gap-2 overflow-y-auto">
          {detail && (
            <>
              <TrackInspector track={track} tracks={tracks ?? []}
                              clip={clip} detail={detail}
                              srcFrame={srcFrame}
                              obs={track
                                ? (evalObs.get(track.id) ?? null)
                                : null}
                              selRange={selRange} busy={busy}
                              onAction={(a) => void onAction(a)}
                              onNavigateSrc={navToSrc}
                              createMode={createMode}
                              onCreateMode={setCreateMode}/>
              <RunReview projectId={projectId} track={track}
                         jobs={jobs} busy={busy}
                         batchTracks={overlayTracks}
                         onChanged={refresh}
                         onStaged={setRunRequest}
                         runRequest={runRequest}
                         applyProposal={applyProposal}
                         onApplyProposal={setApplyProposal}
                         onError={setError}/>
              <div className="rounded border border-line bg-panel p-2">
                <button type="button"
                        className="w-full text-left text-[11px]
                                   font-semibold uppercase
                                   tracking-wide text-faint"
                        onClick={() => setJournalOpen(!journalOpen)}>
                  governed journal ({trackJournal.length})
                  {journalOpen ? " ▾" : " ▸"}</button>
                {journalOpen && (
                  <div className="mt-1 space-y-0.5"
                       data-testid="tracking-journal">
                    {trackJournal.map((c) => (
                      <div key={c.id}
                           className="flex items-center gap-1
                                      text-[10px] text-muted">
                        <span className="flex-1 truncate">
                          {c.command_type}
                          {c.status === "undone"
                            ? " (undone)" : ""}</span>
                        {c.status === "undone" ? (
                          <button type="button" disabled={busy}
                                  className="rounded border
                                             border-line px-1"
                                  onClick={async () => {
                                    setBusy(true);
                                    try {
                                      await redoCommand(projectId,
                                        c.id);
                                      await refresh();
                                    } catch (e) {
                                      setError(e instanceof Error
                                        ? e.message : String(e));
                                    } finally { setBusy(false); }
                                  }}>redo</button>
                        ) : (
                          <button type="button" disabled={busy}
                                  className="rounded border
                                             border-line px-1"
                                  onClick={async () => {
                                    setBusy(true);
                                    try {
                                      await undoCommand(projectId,
                                        c.id);
                                      await refresh();
                                    } catch (e) {
                                      setError(e instanceof Error
                                        ? e.message : String(e));
                                    } finally { setBusy(false); }
                                  }}>undo</button>
                        )}
                      </div>
                    ))}
                    {!trackJournal.length && (
                      <p className="text-[10px] text-faint">
                        no governed tracking commands yet</p>
                    )}
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>

      {/* integrated masking + camera regions */}
      {detail && (
        <div className="rounded border border-line bg-panel">
          <button type="button"
                  className="w-full px-2 py-1 text-left text-[11px]
                             font-semibold uppercase tracking-wide
                             text-faint"
                  onClick={() => setLowerOpen(!lowerOpen)}>
            masking & tracking-assisted camera {lowerOpen ? "▾" : "▸"}
          </button>
          {lowerOpen && (
            <div className="grid grid-cols-2 gap-2 px-2 pb-2"
                 data-testid="tracking-lower">
              <div>
                {clip ? (
                  <MaskPanel clip={clip} detail={detail}
                             clipLocal={clipLocal} busy={busy}
                             onChanged={refresh}/>
                ) : (
                  <p className="p-2 text-[10px] text-faint">
                    select a clip for masking & rotoscoping</p>
                )}
              </div>
              <div>
                {cameras.length > 0 && (
                  <select data-testid="tracking-camera-select"
                          className="mb-1 w-full rounded border
                                     border-line bg-card px-1.5 py-1
                                     text-xs text-fg"
                          value={cam?.id ?? ""}
                          onChange={(e) => setCamId(e.target.value)}>
                    {cameras.map((c) => (
                      <option key={c.id} value={c.id}>{c.name}</option>))}
                  </select>
                )}
                {cam ? (
                  <TrackCameraPanel cam={cam} detail={detail}
                                    tlFrame={editFrame} busy={busy}
                                    onChanged={refresh}/>
                ) : (
                  <p className="p-2 text-[10px] text-faint">
                    no camera rows — create a camera in the Camera
                    panel to bind tracked targets</p>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
