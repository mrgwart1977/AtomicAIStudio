/** AVEP-4-I5 — the professional Compositing workspace (ARCH-B).
 *
 * One workspace over the SHARED edit target (timeline / clip /
 * playhead): the canonical layer list (track position = stacking
 * order — bottom lanes draw first), the layer inspector (enable /
 * blend / matte / lock / opacity / ordering), Original·Composite·
 * Alpha·Matte inspection, inspection-only solo, and the governed
 * proposal envelope. Committed composite/v1 state arrives on the
 * timeline detail's `composite` field; layer=null is the inert
 * neutral state (byte-identical legacy render — never "uncomposited"
 * as a defect).
 *
 * Nothing here commits directly: every control stages a governed
 * preview → the proposal card → approval → commit through the
 * timeline.composite.* / timeline.* / timeline.anim.batch commands.
 * Ordering authority is track position (clip.move), visibility
 * authority is the lane (track.update), opacity authority is the
 * transform channel (anim.batch transform.set) — this surface owns
 * none of them, it routes them.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import clsx from "clsx";
import { apiFetch, listClipMasks } from "../../../api/client";
import { commitCommand, previewCommand }
  from "../../../api/commands";
import type {
  CompositeBlendMode, CompositeMatteMode, Timeline,
  TimelineClip, TimelineDetail, TimelineTrack,
} from "../../../api/types";
import { useApp, type PendingCompositeProposal }
  from "../../../stores/appStore";
import { clipTransformAt, occEnd } from "../preview/frameMap";
import { PreviewPlayer } from "../preview/PreviewPlayer";
import { batchPayload, opTransformSet } from "../anim/animBridge";
import {
  COMPOSITE_BLEND_MODES, COMPOSITE_MATTE_MODES,
  mattePayload, resetLayerPayload, setLayerPayload,
  type CompositeCommandType,
} from "./compositeBridge";

type InspectMode = "composite" | "original" | "alpha" | "matte";

const MATTE_LABEL: Record<CompositeMatteMode, string> = {
  none: "no matte",
  alpha: "alpha matte",
  alpha_inv: "alpha matte (inverted)",
  luma: "luma matte",
  luma_inv: "luma matte (inverted)",
};

const clipLabel = (c: TimelineClip, t?: TimelineTrack) =>
  `${t?.name ?? "?"} · ${c.source_asset_id.slice(-6)} @ ${c.start_frames}f`;

/** Committed ACTIVE matte edges — the DAG check's client view of the
 * same graph composite.check_matte_graph enforces server-side. */
function matteEdges(detail: TimelineDetail): Map<string, string> {
  const edges = new Map<string, string>();
  for (const c of detail.clips) {
    const l = c.composite?.layer;
    if (l?.enabled && l.matte && l.matte.mode !== "none"
        && l.matte.source_clip_id) {
      edges.set(c.id, l.matte.source_clip_id);
    }
  }
  return edges;
}

/** Would binding `clipId → srcId` close a matte cycle? Walks the
 * committed edges from the candidate source — reaching the layer
 * itself means the new edge loops back into it. */
function reaches(edges: Map<string, string>, from: string,
                 to: string): boolean {
  let cur = from;
  const seen = new Set<string>([from]);
  while (edges.has(cur)) {
    cur = edges.get(cur)!;
    if (cur === to) return true;
    if (seen.has(cur)) return false;
    seen.add(cur);
  }
  return false;
}

export function CompositingPage() {
  const projectId = useApp((s) => s.currentProjectId) ?? "";
  const selected = useApp((s) => s.editTimelineId);
  const clipId = useApp((s) => s.editClipId);
  const editFrame = useApp((s) => s.editFrame);
  const setWorkspaceTab = useApp((s) => s.setWorkspaceTab);
  const selectTimeline = useApp((s) => s.selectEditTimeline);
  const selectClip = useApp((s) => s.selectEditClip);

  const [timelines, setTimelines] = useState<Timeline[]>([]);
  const [detail, setDetail] = useState<TimelineDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<InspectMode>("composite");
  const [solo, setSolo] = useState<ReadonlySet<string>>(new Set());
  const [expert, setExpert] = useState(false);
  const [maskCount, setMaskCount] = useState<number | null>(null);
  const [pending, setPending] =
    useState<PendingCompositeProposal | null>(() => {
      const s = useApp.getState();
      return s.pendingCompositeEdit
        && s.pendingCompositeEdit.timelineId === s.editTimelineId
        ? s.pendingCompositeEdit : null;
    });

  const refresh = useCallback(async () => {
    if (!projectId) return;
    const rows = await apiFetch<Timeline[]>(
      `/api/projects/${projectId}/timelines`);
    setTimelines(rows);
    if (!selected && rows.length) selectTimeline(rows[0].id);
    if (!selected) { setDetail(null); return; }
    const d = await apiFetch<TimelineDetail>(
      `/api/projects/${projectId}/timelines/${selected}`);
    setDetail(d);
  }, [projectId, selected, selectTimeline]);

  useEffect(() => { void refresh().catch(
    (e) => setError(e instanceof Error ? e.message : String(e)));
  }, [refresh]);

  /* proposal envelope — preserved across workspace switches. */
  useEffect(() => {
    const st = useApp.getState();
    if (pending) { st.setPendingCompositeEdit(pending); return; }
    const cur = st.pendingCompositeEdit;
    if (cur && cur.timelineId === st.editTimelineId) {
      st.setPendingCompositeEdit(null);
    }
  }, [pending]);
  useEffect(() => {
    const st = useApp.getState();
    if (!pending && st.pendingCompositeEdit
        && st.pendingCompositeEdit.timelineId === selected) {
      setPending(st.pendingCompositeEdit);
    }
  }, [selected, pending]);
  const pendingHere = pending && pending.timelineId === selected
    ? pending : null;
  /* a staged proposal pins the timeline revision it previewed —
   * commits after other mutations refuse server-side; show the drift
   * honestly instead of pretending the pin is live. */
  const pendingStale = !!pendingHere && !!detail
    && (pendingHere.payload.expected_timeline as
        { revision?: number } | undefined)?.revision
      !== detail.revision;

  const clip = useMemo(
    () => detail?.clips.find((c) => c.id === clipId) ?? null,
    [detail, clipId]);
  const clipTrack = clip
    ? detail?.tracks.find((t) => t.id === clip.track_id) : undefined;

  /* canonical layer order — track position asc = bottom→top; the
   * list shows top first. Only video lanes hold composite layers. */
  const layers = useMemo(() => {
    if (!detail) return [] as { c: TimelineClip; t: TimelineTrack }[];
    return detail.clips
      .map((c) => ({ c, t: detail.tracks.find(
          (x) => x.id === c.track_id)! }))
      .filter((r) => r.t && r.t.kind !== "audio")
      .sort((a, b) => b.t.position - a.t.position
        || a.c.start_frames - b.c.start_frames);
  }, [detail]);

  /* matte-source candidates for the selected layer: same-timeline
   * visual clips, never itself, never a DAG-closing edge. */
  const matteCandidates = useMemo(() => {
    if (!detail || !clip) return [] as TimelineClip[];
    const edges = matteEdges(detail);
    edges.delete(clip.id);
    return detail.clips.filter((c) => {
      if (c.id === clip.id) return false;
      const t = detail.tracks.find((x) => x.id === c.track_id);
      if (!t || t.kind === "audio") return false;
      return !reaches(edges, c.id, clip.id);
    });
  }, [detail, clip]);

  /* mask-stack count for the selected clip (correspondence badge —
   * read-only fetch, failures report as unknown, never zero). */
  useEffect(() => {
    setMaskCount(null);
    if (!projectId || !clip) return;
    let live = true;
    listClipMasks(projectId, clip.id)
      .then((s) => { if (live) setMaskCount(s.masks.length); })
      .catch(() => { if (live) setMaskCount(-1); });
    return () => { live = false; };
  }, [projectId, clip?.id]);

  /* ── governed staging ── */
  const stage = useCallback(async (
    label: string, command: string,
    payload: Record<string, unknown>,
  ) => {
    if (!projectId || !selected || !clip) return;
    setError(null); setBusy(true);
    try {
      const proposal = await previewCommand(projectId, command, payload);
      setPending({ workspace: "compositing", label, command, payload,
        proposal, timelineId: selected, clipId: clip.id });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }, [projectId, selected, clip]);

  const applyPending = useCallback(async () => {
    if (!projectId || !pendingHere) return;
    setBusy(true); setError(null);
    try {
      const rev = useApp.getState().currentProject()?.revision ?? 0;
      await commitCommand(projectId, rev,
        pendingHere.command as CompositeCommandType,
        pendingHere.payload, "timeline");
      setPending(null);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }, [projectId, pendingHere, refresh]);

  if (!projectId) {
    return <div className="p-6 text-sm text-muted">No project.</div>;
  }

  const layer = clip?.composite?.layer ?? null;
  const locked = !!layer?.locked;

  /* evaluated opacity at the playhead — the transform channel is the
   * authority; the control writes its static fallback. */
  const clipLocal = clip ? editFrame - clip.start_frames : 0;
  const opacityEval = clip && detail
    ? clipTransformAt(clip.animation, clipLocal, {
        inFrame: clip.in_frame,
        rateNum: clip.src_fps_num * detail.fps_den,
        rateDen: clip.src_fps_den * detail.fps_num,
      }).opacity ?? 1
    : 1;

  /* ordering authority — adjacent visual lanes. */
  const trackOf = (c: TimelineClip) =>
    detail?.tracks.find((t) => t.id === c.track_id);
  const visualTracks = (detail?.tracks ?? [])
    .filter((t) => t.kind !== "audio")
    .sort((a, b) => a.position - b.position);
  const trackIdx = clipTrack
    ? visualTracks.findIndex((t) => t.id === clipTrack.id) : -1;
  const above = trackIdx >= 0 ? visualTracks[trackIdx + 1] : undefined;
  const below = trackIdx >= 0 ? visualTracks[trackIdx - 1] : undefined;

  const inspect = mode === "composite" || !clip
    ? null : { mode, clipId: clip.id };

  return (
    <div className="mx-auto max-w-6xl space-y-3 p-4 text-sm">
      {/* header — shared edit target + inspection mode */}
      <div className="flex flex-wrap items-center gap-3">
        <select
          data-testid="comp-timeline"
          className="rounded border border-line bg-card px-2 py-1 text-xs"
          value={selected ?? ""}
          onChange={(e) => selectTimeline(e.target.value || null)}>
          {timelines.map((t) => (
            <option key={t.id} value={t.id}>{t.name}</option>))}
        </select>
        <span className="text-[11px] text-muted">
          frame {editFrame}
          {detail ? ` · rev ${detail.revision}` : ""}
        </span>
        <div className="ml-auto flex items-center gap-1"
             role="group" aria-label="inspection mode">
          {(["composite", "original", "alpha", "matte"] as const)
            .map((m) => (
            <button key={m} type="button"
              data-testid={`comp-inspect-${m}`}
              onClick={() => setMode(m)}
              disabled={m !== "composite" && !clip}
              title={m === "composite"
                ? "the full layer composite"
                : m === "original"
                  ? "the selected layer's evaluated source frame — "
                    + "no blend, no matte"
                  : m === "alpha"
                    ? "the selected layer's effective alpha plane "
                      + "(post-matte) as luminance"
                    : "the matte image the selected layer samples"}
              className={clsx(
                "rounded px-2 py-0.5 text-[11px] capitalize",
                mode === m
                  ? "bg-teal/80 text-ink"
                  : "border border-line text-muted hover:text-fg",
                m !== "composite" && !clip && "opacity-40")}>
              {m}
            </button>))}
          <button type="button" data-testid="comp-expert"
            onClick={() => setExpert((v) => !v)}
            className={clsx("ml-2 rounded border px-2 py-0.5 text-[11px]",
              expert ? "border-teal/50 text-teal"
                     : "border-line text-muted")}>
            {expert ? "pro ✓" : "basic"}
          </button>
        </div>
      </div>

      {error && (
        <p data-testid="comp-error"
           className="rounded border border-danger/50 bg-danger/10
                      px-2 py-1 text-[11px] text-danger">{error}</p>)}

      {/* staged governed proposal card */}
      {pendingHere && (
        <div data-testid="comp-proposal"
             className="rounded border border-teal/40 bg-card p-2
                        text-[11px]">
          <p className="text-teal">
            {pendingHere.label} — {pendingHere.proposal.summary}</p>
          {pendingStale && (
            <p className="mt-0.5 text-amber-200">
              ⚠ the timeline changed since this preview — approval
              will refuse; cancel and re-stage.</p>)}
          {pendingHere.proposal.warnings.map((w, i) => (
            <p key={i} className="mt-0.5 text-amber-200">⚠ {w}</p>))}
          <div className="mt-1 flex gap-2">
            <button type="button" disabled={busy || pendingStale}
                    data-testid="comp-proposal-apply"
                    className="rounded bg-teal/80 px-2 py-0.5 text-ink
                               disabled:opacity-40"
                    onClick={() => void applyPending()}>
              apply</button>
            <button type="button"
                    data-testid="comp-proposal-cancel"
                    className="rounded border border-line px-2 py-0.5
                               text-muted"
                    onClick={() => setPending(null)}>
              cancel</button>
          </div>
        </div>
      )}

      {/* preview — composite view + inspection modes */}
      {detail && (
        <PreviewPlayer detail={detail} projectId={projectId}
                       inspect={inspect} solo={solo} />)}
      {!detail && (
        <p className="text-xs text-muted">Loading timeline…</p>)}

      <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_320px]">
        {/* ── canonical layer list (top first) ── */}
        <div className="rounded border border-line bg-panel p-2">
          <p className="mb-1 text-[11px] font-medium text-muted">
            layers — top first · track position is the stacking
            authority</p>
          {layers.length === 0 && (
            <p className="text-[11px] text-faint">
              no visual layers on this timeline</p>)}
          <ul data-testid="comp-layers" className="space-y-0.5">
            {layers.map(({ c, t }) => {
              const l = c.composite?.layer ?? null;
              const active = !!l && l.enabled !== false;
              const isSel = c.id === clipId;
              const presents = t.visible
                && editFrame >= c.start_frames
                && detail != null
                && editFrame < occEnd(c, detail.fps_num,
                                      detail.fps_den);
              return (
                <li key={c.id}
                    data-testid={`comp-layer-${c.id}`}
                    className={clsx(
                      "flex items-center gap-1.5 rounded px-1.5 py-1",
                      isSel ? "bg-teal/10 ring-1 ring-teal/40"
                            : "hover:bg-card")}>
                  <button type="button"
                    data-testid={`comp-select-${c.id}`}
                    onClick={() => selectClip(isSel ? null : c.id)}
                    className="min-w-0 flex-1 truncate text-left text-xs">
                    {clipLabel(c, t)}
                    {!presents && (
                      <span className="ml-1 text-faint">(out)</span>)}
                  </button>
                  {/* badges — honest committed state */}
                  {l?.locked && (
                    <span title="composite properties locked"
                          className="text-[10px] text-amber-200">🔒</span>)}
                  {l && !l.enabled && (
                    <span title="composite state inert — legacy path"
                          className="text-[10px] text-faint">inert</span>)}
                  {active && l.blend_mode !== "normal" && (
                    <span className="rounded bg-card px-1 text-[10px]
                                     text-teal">{l.blend_mode}</span>)}
                  {active && l.matte.mode !== "none" && (
                    <span className="rounded bg-card px-1 text-[10px]
                                     text-violet-300">
                      {l.matte.mode.replace("_", "-")}</span>)}
                  {!!c.spatial?.binding?.enabled && (
                    <span title="enabled spatial binding — preview "
                          className="text-[10px] text-amber-200">sp</span>)}
                  {/* lane visibility (track authority) */}
                  <button type="button"
                    data-testid={`comp-eye-${c.id}`}
                    title={t.visible
                      ? `lane '${t.name}' visible — click hides the
                         whole lane`
                      : `lane '${t.name}' hidden — click shows it`}
                    disabled={busy}
                    onClick={() => void stage(
                      `${t.visible ? "hide" : "show"} lane '${t.name}'`,
                      "timeline.track.update",
                      { timeline_id: detail!.id, track_id: t.id,
                        visible: !t.visible,
                        expected_timeline: { id: detail!.id,
                          revision: detail!.revision } })}
                    className="px-0.5 text-[11px] disabled:opacity-40">
                    {t.visible ? "👁" : "–"}
                  </button>
                  {/* inspection-only solo */}
                  <button type="button"
                    data-testid={`comp-solo-${c.id}`}
                    title="inspection-only solo — draws only soloed
                           layers; never changes committed state"
                    onClick={() => setSolo((s) => {
                      const n = new Set(s);
                      if (n.has(c.id)) n.delete(c.id); else n.add(c.id);
                      return n;
                    })}
                    className={clsx("rounded px-1 text-[10px]",
                      solo.has(c.id)
                        ? "bg-teal/70 text-ink"
                        : "border border-line text-muted")}>
                    S
                  </button>
                </li>);
            })}
          </ul>
        </div>

        {/* ── inspector ── */}
        <div className="rounded border border-line bg-panel p-2
                        text-xs">
          <p className="mb-1 text-[11px] font-medium text-muted">
            inspector</p>
          {!clip && (
            <p className="text-[11px] text-faint">
              select a layer to edit its composite properties</p>)}
          {clip && (
            <div className="space-y-2" data-testid="comp-inspector">
              <p className="truncate font-medium">
                {clipLabel(clip, clipTrack)}</p>

              {/* correspondence — the layer's other authored state */}
              <div className="flex flex-wrap gap-1 text-[10px]">
                <button type="button"
                  data-testid="comp-nav-anim"
                  onClick={() => setWorkspaceTab("animation")}
                  className="rounded border border-line px-1.5 py-0.5
                             text-muted hover:text-fg"
                  title="open the Animation workspace">
                  anim {clip.animation?.channels?.length
                    ? `(${clip.animation.channels.length})` : "—"}
                </button>
                <button type="button"
                  data-testid="comp-nav-tracking"
                  onClick={() => setWorkspaceTab("tracking")}
                  className="rounded border border-line px-1.5 py-0.5
                             text-muted hover:text-fg"
                  title="open the Tracking workspace (masks, tracks,
                         tracking-assisted camera)">
                  masks {maskCount === null ? "…"
                    : maskCount < 0 ? "?" : `(${maskCount})`}
                </button>
                {!!clip.spatial?.binding?.enabled && (
                  <span className="rounded border border-amber-500/40
                                   px-1.5 py-0.5 text-amber-200"
                        title="enabled spatial binding — the export
                               refuses interactive-composite admission">
                    spatial</span>)}
                {!!clip.camera?.camera && (
                  <span className="rounded border border-line px-1.5
                                   py-0.5 text-muted"
                        title="a camera assignment covers this clip's
                               shot — evaluated post-composite">
                    camera</span>)}
              </div>

              {!layer && (
                <div>
                  <p className="mb-1 text-[11px] text-faint">
                    no composite layer — the clip renders through the
                    neutral legacy path</p>
                  <button type="button" disabled={busy}
                    data-testid="comp-create-layer"
                    className="rounded bg-teal/80 px-2 py-0.5 text-ink
                               disabled:opacity-40"
                    onClick={() => void stage(
                      "create composite layer",
                      "timeline.composite.set",
                      setLayerPayload({ detail: detail!, clipId: clip.id }))}>
                    create layer</button>
                </div>
              )}

              {layer && (
                <>
                  <label className="flex items-center gap-2 text-[11px]">
                    <input type="checkbox"
                      data-testid="comp-enabled"
                      checked={layer.enabled}
                      disabled={busy || locked}
                      onChange={(e) => void stage(
                        `${e.target.checked ? "enable" : "disable"} `
                          + "composite layer",
                        "timeline.composite.set",
                        setLayerPayload({ detail: detail!,
                          clipId: clip.id,
                          enabled: e.target.checked }))} />
                    composite enabled
                    <span className="text-faint">
                      (off = inert legacy path)</span>
                  </label>

                  <label className="flex items-center gap-2 text-[11px]">
                    blend
                    <select data-testid="comp-blend"
                      className="rounded border border-line bg-card
                                 px-1.5 py-0.5"
                      value={layer.blend_mode}
                      disabled={busy || locked}
                      onChange={(e) => void stage(
                        `blend ${e.target.value}`,
                        "timeline.composite.set",
                        setLayerPayload({ detail: detail!,
                          clipId: clip.id,
                          blendMode: e.target.value as CompositeBlendMode }))}>
                      {COMPOSITE_BLEND_MODES.map((b) => (
                        <option key={b} value={b}>{b}</option>))}
                    </select>
                  </label>

                  <div className="space-y-1">
                    <label className="flex items-center gap-2 text-[11px]">
                      matte
                      <select data-testid="comp-matte-mode"
                        className="rounded border border-line bg-card
                                   px-1.5 py-0.5"
                        value={layer.matte.mode}
                        disabled={busy || locked}
                        onChange={(e) => {
                          const m = e.target.value as CompositeMatteMode;
                          void stage(`matte ${m}`,
                            "timeline.composite.matte",
                            mattePayload({ detail: detail!,
                              clipId: clip.id, mode: m,
                              sourceClipId: m === "none" ? null
                                : layer.matte.source_clip_id
                                  ?? matteCandidates[0]?.id ?? null }));
                        }}>
                        {COMPOSITE_MATTE_MODES.map((m) => (
                          <option key={m} value={m}>
                            {MATTE_LABEL[m]}</option>))}
                      </select>
                    </label>
                    {layer.matte.mode !== "none" && (
                      <label className="flex items-center gap-2
                                        text-[11px]">
                        source
                        <select data-testid="comp-matte-source"
                          className="min-w-0 flex-1 rounded border
                                     border-line bg-card px-1.5 py-0.5"
                          value={layer.matte.source_clip_id ?? ""}
                          disabled={busy || locked}
                          onChange={(e) => void stage(
                            "rebind matte source",
                            "timeline.composite.matte",
                            mattePayload({ detail: detail!,
                              clipId: clip.id,
                              mode: layer.matte.mode,
                              sourceClipId: e.target.value }))}>
                          {layer.matte.source_clip_id
                            && !matteCandidates.some(
                              (c) => c.id === layer.matte.source_clip_id)
                            && <option value={layer.matte.source_clip_id}>
                              {layer.matte.source_clip_id.slice(-6)}
                              {" (unresolved)"}</option>}
                          {matteCandidates.map((c) => (
                            <option key={c.id} value={c.id}>
                              {clipLabel(c, trackOf(c))}</option>))}
                        </select>
                      </label>)}
                  </div>

                  {/* opacity — transform-channel authority */}
                  <div className="space-y-0.5">
                    <p className="text-[11px]">
                      opacity {Math.round(opacityEval * 100)}%
                      <span className="ml-1 text-faint">
                        (transform channel)</span>
                    </p>
                    <input type="range" min={0} max={100}
                      data-testid="comp-opacity"
                      value={Math.round(opacityEval * 100)}
                      disabled={busy}
                      onChange={(e) => void stage(
                        `opacity ${e.target.value}%`,
                        "timeline.anim.batch",
                        batchPayload(
                          [opTransformSet(clip.id,
                            { opacity: Number(e.target.value) / 100 })],
                          detail!))} />
                  </div>

                  {expert && (
                    <div className="space-y-1 border-t border-line pt-2">
                      {/* ordering — track-position authority */}
                      <div className="flex items-center gap-2 text-[11px]">
                        order
                        <button type="button" disabled={busy || !above}
                          data-testid="comp-order-up"
                          className="rounded border border-line px-1.5
                                     py-0.5 disabled:opacity-40"
                          onClick={() => void stage(
                            `raise layer onto '${above!.name}'`,
                            "timeline.clip.move",
                            { timeline_id: detail!.id,
                              clip_id: clip.id,
                              to_track_id: above!.id,
                              start_frames: clip.start_frames,
                              expected_timeline: {
                                id: detail!.id,
                                revision: detail!.revision } })}>
                          ↑ up</button>
                        <button type="button" disabled={busy || !below}
                          data-testid="comp-order-down"
                          className="rounded border border-line px-1.5
                                     py-0.5 disabled:opacity-40"
                          onClick={() => void stage(
                            `lower layer onto '${below!.name}'`,
                            "timeline.clip.move",
                            { timeline_id: detail!.id,
                              clip_id: clip.id,
                              to_track_id: below!.id,
                              start_frames: clip.start_frames,
                              expected_timeline: {
                                id: detail!.id,
                                revision: detail!.revision } })}>
                          ↓ down</button>
                      </div>
                      <label className="flex items-center gap-2
                                        text-[11px]">
                        <input type="checkbox"
                          data-testid="comp-locked"
                          checked={layer.locked}
                          disabled={busy}
                          onChange={(e) => void stage(
                            `${e.target.checked ? "lock" : "unlock"} `
                              + "composite properties",
                            "timeline.composite.set",
                            setLayerPayload({ detail: detail!,
                              clipId: clip.id,
                              locked: e.target.checked }))} />
                        lock composite properties
                        <span className="text-faint">
                          (render-inert)</span>
                      </label>
                      <button type="button" disabled={busy || locked}
                        data-testid="comp-reset"
                        className="rounded border border-danger/50
                                   px-2 py-0.5 text-danger
                                   disabled:opacity-40"
                        onClick={() => void stage(
                          "reset composite layer",
                          "timeline.composite.reset",
                          resetLayerPayload({ detail: detail!,
                            clipId: clip.id }))}>
                        reset layer</button>
                    </div>
                  )}
                </>)}
            </div>)}
        </div>
      </div>
    </div>
  );
}
