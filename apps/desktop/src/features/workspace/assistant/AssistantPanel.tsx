import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import clsx from "clsx";
import { apiFetch } from "../../../api/client";
import type {
  AnimPreset, TimelineClip, TimelineDetail,
} from "../../../api/types";
import {
  useApp, EMPTY_ASSISTANT_SESSION, type AssistantSession,
  type PendingEditProposal,
} from "../../../stores/appStore";
import { clipTlExtent } from "../timelineMath";
import { canonicalJson } from "../anim/animEval";
import {
  commitOps, describeEffect, isStaleError, previewOps, proposalStale,
  type AnimOp,
} from "../anim/animBridge";
import { parseIntent } from "./intent";
import {
  planRecipe, RECIPES, type Overrides, type RecipeId,
} from "./recipes";
import {
  GRAPH_TRIGGER, graphContext, graphValueAction, parseGraphIntent,
  planGraphActions, transformGraphAction, type GraphCtx,
} from "./graphAssist";
import { animClipboard } from "../anim/animOps";
import { fetchPresets } from "../anim/presetBridge";
import {
  parsePresetIntent, planPresetApply, PRESET_TRIGGER,
  recommendPresets,
} from "./presetAssist";

/** AVEP-1-I5 — persistent contextual creative assistant.
 *
 * A local, rule-based helper: deterministic recipe recommendations +
 * a bounded supported-intent interpreter. It reads the SHARED editing
 * context (timeline/clip/playhead/selection/pending proposal), plans
 * staged ops, previews them through the nine-command bridge and only
 * commits on explicit approval. Recommendation/override context lives
 * in a per-timeline session — preserved across workspace switches,
 * isolated between timelines, cleared on project switch. No external
 * model, no natural-language reasoning claims, no background agency. */

const WORKSPACE_LABEL: Record<string, string> = {
  guided_edit: "Guided Edit", timeline: "Professional",
  animation: "Animation", assistant: "the Assistant",
};

export function AssistantPanel() {
  const project = useApp((s) => s.currentProject());
  const refreshProject = useApp((s) => s.refreshProjectData);
  const open = useApp((s) => s.assistantOpen);
  const setOpen = useApp((s) => s.setAssistantOpen);
  const tlId = useApp((s) => s.editTimelineId);
  const clipId = useApp((s) => s.editClipId);
  const clipIds = useApp((s) => s.editClipIds);
  const trackId = useApp((s) => s.editTrackId);
  const frame = useApp((s) => s.editFrame);
  const tab = useApp((s) => s.workspaceTab);
  const pendingShared = useApp((s) => s.pendingEdit);
  const graphSel = useApp((s) => s.editGraphSel);
  const sessions = useApp((s) => s.assistantSessions);
  const setSession = useApp((s) => s.setAssistantSession);

  const session: AssistantSession = (tlId && sessions[tlId])
    ? sessions[tlId] : EMPTY_ASSISTANT_SESSION;
  const patchSession = useCallback((p: Partial<AssistantSession>) => {
    if (!tlId) return;
    setSession(tlId, { ...session, ...p });
  }, [tlId, session, setSession]);

  const [detail, setDetail] = useState<TimelineDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [parsed, setParsed] = useState<ReturnType<typeof parseIntent> | null>(null);
  /** AVEP-2-I4 — the preset library this project's recommendations
   * and preset-addressed prompts resolve against. Refetched when the
   * project or panel opens; builtin/user scopes both surface. */
  const [presetLib, setPresetLib] = useState<AnimPreset[]>([]);

  const pid = project?.id;
  const seq = useRef(0);
  const refreshDetail = useCallback(async () => {
    if (!pid || !tlId) { setDetail(null); return; }
    const p = pid, t = tlId;
    const s = ++seq.current;
    const d = await apiFetch<TimelineDetail>(
      `/api/projects/${p}/timelines/${t}`);
    if (s !== seq.current ||
        useApp.getState().currentProjectId !== p ||
        useApp.getState().editTimelineId !== t) return;
    setDetail(d);
  }, [pid, tlId]);
  useEffect(() => {
    refreshDetail().catch(
      (e) => setError(e instanceof Error ? e.message : String(e)));
  }, [refreshDetail]);

  useEffect(() => {
    if (!pid || !open) { setPresetLib([]); return; }
    let live = true;
    fetchPresets(pid, { limit: 100 })
      .then((l) => { if (live) setPresetLib(l.items); })
      .catch(() => { if (live) setPresetLib([]); });
    return () => { live = false; };
  }, [pid, open]);

  const clip: TimelineClip | null = detail?.clips.find(
    (c) => c.id === clipId) ?? null;
  const extent = clip ? clipTlExtent(clip, detail!) : 0;
  const fps = detail ? detail.fps_num / detail.fps_den : 0;
  const clipLocal = clip ? frame - clip.start_frames : 0;

  /** I2-QM (R03) — resolve the published curve-graph selection
   * against authoritative committed state. Ops covered by the shared
   * pending proposal mark the key pending — committed values are
   * reported, never the staged projection. */
  const selForGraph = graphSel && clip && detail &&
    graphSel.timelineId === detail.id &&
    graphSel.clipId === clip.id ? graphSel : null;
  const gctx: GraphCtx | null = useMemo(() =>
    clip && detail && selForGraph
      ? graphContext(clip, detail, selForGraph,
          pendingShared && pendingShared.timelineId === tlId
            ? pendingShared.ops : [])
      : null,
  [clip, detail, selForGraph, pendingShared, tlId]);
  const gactions = useMemo(() => gctx
    ? planGraphActions(gctx,
        selForGraph!.keys.length ? selForGraph!.keys
          : [{ channelId: gctx.channel.id, keyId: gctx.key.id,
               param: gctx.sel.param }])
    : [], [gctx, selForGraph]);

  const plan = useMemo(() => {
    if (!session.recipeId || !clip || !detail) return null;
    return planRecipe(session.recipeId as RecipeId,
      { clip, detail, extent }, session.overrides as Overrides);
  }, [session.recipeId, session.overrides, clip, detail, extent]);

  /** AVEP-2-I4 — contextual preset recommendations: consume the
   * ACTUAL clip (keyed channels, extent, export posture) and rank the
   * live library with reasons; a click pins a presetRequest. */
  const presetRecs = useMemo(() =>
    clip && detail && presetLib.length
      ? recommendPresets(
          { clip, detail, extent, clipLocal }, presetLib, 4)
      : [], [clip, detail, extent, clipLocal, presetLib]);

  /** Bounded multi-clip surface — the actual selection, capped; the
   * plan explains the pinning. */
  const presetClips = useMemo(() => {
    if (!detail || !clip) return [];
    const sel = clipIds.length ? clipIds : [clip.id];
    return detail.clips.filter((c) => sel.includes(c.id)).slice(0, 8);
  }, [detail, clip, clipIds]);

  /** The shared pending envelope — the panel only acts on it when it
   * belongs to THIS timeline and (for session fingerprinting) was
   * staged by the assistant. */
  const pending: PendingEditProposal | null = pendingShared &&
    pendingShared.timelineId === tlId ? pendingShared : null;
  const stale = proposalStale(pending, detail);
  const fingerprint = pending ? canonicalJson(pending.ops) : null;
  const drifted = !!pending && pending.workspace === "assistant" &&
    session.stagedOpsJson !== null &&
    session.stagedOpsJson !== fingerprint;

  const run = async (commit: () => Promise<unknown>): Promise<boolean> => {
    setError(null); setBusy(true);
    try {
      await commit();
      await Promise.all([refreshDetail(), refreshProject()]);
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    } finally { setBusy(false); }
  };

  /** Discard an assistant-staged proposal for this timeline when the
   * request changed — approval must apply the actually-previewed ops,
   * so a changed request requires a fresh preview (I5-F). Returns the
   * user-facing note when a proposal was dropped. */
  const discardAssistantStaged = (): string | null => {
    const st = useApp.getState();
    if (st.pendingEdit && st.pendingEdit.workspace === "assistant" &&
        st.pendingEdit.timelineId === tlId) {
      st.setPendingEdit(null);
      return "request changed — the previous proposal was " +
        "discarded; preview again";
    }
    return null;
  };

  const pickRecipe = (id: string | null) => {
    const discarded = discardAssistantStaged();
    setParsed(null);
    patchSession({ recipeId: id, graphRequest: null, presetRequest: null,
      note: discarded, ...(discarded ? { stagedOpsJson: null } : {}) });
  };

  /** AVEP-2-I4 — stage a pinned preset apply from a recommendation or
   * a resolved prompt: same previewOpsList bridge, same session
   * fingerprint, same explicit-approval requirement. */
  const stagePresetRequest = (preset: AnimPreset,
                              ov: Parameters<typeof planPresetApply>[3]) => {
    if (!clip || !detail || !presetClips.length) return;
    const res = planPresetApply(preset, presetClips,
      { clip, detail, extent, clipLocal }, ov);
    setParsed({ recipe: null, overrides: {},
      understood: res.explain, issues: res.issues });
    if (!res.ok) return;
    const discarded = discardAssistantStaged();
    patchSession({
      presetRequest: {
        label: res.explain[0] ?? `preset ${preset.name}`,
        ops: res.ops as Record<string, unknown>[],
        presetId: preset.id, count: res.ops.length },
      graphRequest: null,
      note: discarded,
      ...(discarded ? { stagedOpsJson: null } : {}) });
  };

  /** Preview a resolved op list through the governed bridge — recipe
   * plans and graph-context requests share this single path. */
  const previewOpsList = (ops: AnimOp[]) => {
    if (!project || !detail || !ops.length) return;
    setError(null); setBusy(true);
    void previewOps(project.id, ops, detail)
      .then((proposal) => {
        useApp.getState().setPendingEdit({
          workspace: "assistant", ops: ops as Record<string, unknown>[],
          proposal, timelineId: detail.id,
          timelineRevision: detail.revision });
        patchSession({ stagedOpsJson: canonicalJson(ops), note: null });
      })
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const previewPlan = () => {
    if (!plan || !plan.ok || !plan.ops.length) return;
    previewOpsList(plan.ops as AnimOp[]);
  };

  const applyPending = () => {
    if (!project || !detail || !pending) return;
    const ops = pending.ops as AnimOp[];
    void run(() => commitOps(project.id, ops, detail))
      .then((ok) => {
        if (ok) {
          useApp.getState().setPendingEdit(null);
          patchSession({ stagedOpsJson: null,
            note: `${pending.proposal.summary} — applied; Undo is ` +
              "available in the workspace header" });
        }
      });
  };

  const rePreview = () => {
    if (!project || !detail || !pending) return;
    const ops = pending.ops as AnimOp[];
    setError(null); setBusy(true);
    void previewOps(project.id, ops, detail)
      .then((proposal) => {
        useApp.getState().setPendingEdit({
          workspace: pending.workspace, ops: pending.ops, proposal,
          timelineId: detail.id, timelineRevision: detail.revision });
        if (pending.workspace === "assistant") {
          patchSession({ stagedOpsJson: canonicalJson(ops) });
        }
      })
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const interpret = () => {
    const text = session.prompt.trim();
    if (!text) return;
    /* I2-QM (R03) — prompts addressing the graph selection route to
     * the bounded graph grammar; resolved ops pin the canonical
     * selection AT INTERPRET TIME (a later selection change cannot
     * redirect the request — divergence is disclosed below). */
    if (GRAPH_TRIGGER.test(text)) {
      const gp = parseGraphIntent(text, gctx);
      let issues = gp.issues;
      let act: ReturnType<typeof graphValueAction> | null = null;
      if (gp.transform && clip && detail) {
        /* AVEP-2-I3 — advanced-operation request: resolve against the
         * pinned canonical selection (transformGraphAction refuses
         * absent selection/clipboard rather than redirecting). */
        const all = selForGraph?.keys.length ? selForGraph.keys
          : gctx ? [{ channelId: gctx.channel.id, keyId: gctx.key.id,
                      param: gctx.sel.param }] : [];
        const res = transformGraphAction(clip, detail, all,
          gp.transform, animClipboard.get(), clipLocal);
        issues = [...issues, ...res.issues];
        setParsed({ recipe: null, overrides: {},
          understood: gp.understood, issues });
        if (!res.action) return;
        const discarded = discardAssistantStaged();
        const first = all[0];
        patchSession({ presetRequest: null,
          graphRequest: {
            label: res.action.label,
            ops: res.action.ops as Record<string, unknown>[],
            target: first
              ? { channelId: first.channelId, keyId: first.keyId,
                  param: first.param }
              : { channelId: "", keyId: "", param: "" },
            count: res.action.ops.length },
          note: discarded,
          ...(discarded ? { stagedOpsJson: null } : {}) });
        return;
      }
      if (gp.actionId && gctx) {
        const all = selForGraph!.keys.length ? selForGraph!.keys
          : [{ channelId: gctx.channel.id, keyId: gctx.key.id,
               param: gctx.sel.param }];
        act = gp.actionId === "set-value"
          ? graphValueAction(gctx, gp.value ?? NaN)
          : planGraphActions(gctx, all)
              .find((a) => a.id === gp.actionId) ?? null;
        if (!act || !act.ops.length) {
          issues = [...issues, `the requested action does not apply ` +
            `to key ${gctx.key.id} as committed`];
          act = null;
        }
      }
      setParsed({ recipe: null, overrides: {},
        understood: gp.understood, issues });
      if (!act) return;
      const discarded = discardAssistantStaged();
      patchSession({ presetRequest: null,
        graphRequest: {
          label: act.label,
          ops: act.ops as Record<string, unknown>[],
          target: { channelId: gctx!.channel.id, keyId: gctx!.key.id,
            param: gctx!.sel.param },
          count: act.ops.length },
        note: discarded,
        ...(discarded ? { stagedOpsJson: null } : {}) });
      return;
    }
    /* AVEP-2-I4 — prompts addressing the preset library route to the
     * bounded preset grammar. Resolved requests pin the ops at
     * interpret time against the ACTUAL selected clips; ambiguity or
     * out-of-range parameters become issues, never mutations. */
    if (PRESET_TRIGGER.test(text) && clip && detail &&
        (presetLib.length > 0 || /\bpresets?\b/i.test(text))) {
      const pp = parsePresetIntent(text, presetLib,
        { fps: fps || 24, extent, clipLocal });
      if (!pp.preset) {
        setParsed({ recipe: null, overrides: {},
          understood: pp.understood, issues: pp.issues });
        return;
      }
      stagePresetRequest(pp.preset, pp.overrides);
      return;
    }
    const p = parseIntent(text, fps || 24);
    setParsed(p);
    // A prompt that names a recipe replaces the whole request
    // (recipe + its parsed overrides); a prompt with only overrides
    // retunes the current recipe; one that parses to neither leaves
    // the request untouched (its issues are just shown).
    const recipe = p.recipe ?? session.recipeId;
    const overrides = (p.recipe || Object.keys(p.overrides).length)
      ? p.overrides : session.overrides as Overrides;
    // Changing the request invalidates any approval staged from the
    // previous one — a fresh preview is required.
    const changed = recipe !== session.recipeId ||
      canonicalJson(overrides) !== canonicalJson(session.overrides);
    const discarded = changed ? discardAssistantStaged() : null;
    patchSession({
      recipeId: recipe,
      overrides: overrides as Record<string, unknown>,
      graphRequest: null, presetRequest: null,
      note: discarded,
      ...(discarded ? { stagedOpsJson: null } : {}) });
  };

  const staleError = !!error && isStaleError(error);

  if (!open) {
    return (
      <button onClick={() => setOpen(true)}
        aria-label="Open the assistant"
        title="Assistant — local rule-based animation help"
        className="flex w-10 shrink-0 flex-col items-center gap-2 border-l border-line bg-panel/60 py-3 text-muted hover:text-teal"
        data-testid="assistant-collapsed">
        <span aria-hidden>✦</span>
        <span className="text-[9px] tracking-wide [writing-mode:vertical-rl]">
          Assistant
        </span>
      </button>
    );
  }

  return (
    <aside className="flex w-80 shrink-0 flex-col border-l border-line bg-panel/60"
      data-testid="assistant-panel" aria-label="Assistant panel">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-faint">
          Assistant
        </h2>
        <span className="rounded border border-line px-1 text-[9px] text-faint"
          title="Local deterministic recommendations — no external AI">
          local · rule-based
        </span>
        <button onClick={() => setOpen(false)} aria-label="Collapse the assistant"
          className="ml-auto text-muted hover:text-fg">⨉</button>
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3 text-[11px]">
        {/* shared editing context */}
        <section className="rounded border border-line bg-card p-2"
          data-testid="assistant-context">
          <h3 className="text-[10px] font-semibold uppercase text-faint">
            Working on
          </h3>
          {!detail || !clip ? (
            <p className="mt-1 text-muted">
              {!tlId
                ? "No timeline selected — pick one in any editing workspace."
                : detail && !clip
                  ? `Timeline ${detail.name} (r${detail.revision}) — ` +
                    "pick a clip to get animation suggestions."
                  : "Loading context…"}
            </p>
          ) : (
            <div className="mt-1 space-y-0.5 text-muted">
              <p>Timeline <strong className="text-fg">{detail.name}</strong>
                {" "}r{detail.revision} · {fps.toFixed(2)} fps</p>
              <p>Clip <strong className="text-fg">{clip.id.slice(-6)}</strong>
                {" · clip-local "}{clipLocal}f of {Math.round(extent)}f
                {clipIds.length > 1 ? ` · ${clipIds.length} clips selected` : ""}
                {trackId ? ` · track ${trackId.slice(-6)}` : ""}</p>
              <p>{(clip.animation?.channels ?? []).length} animation
                channel(s)
                {(clip.animation?.channels ?? [])
                  .filter((c) => c.enabled && c.keys.length > 0)
                  .length
                  ? ` (${clip.animation!.channels
                      .filter((c) => c.enabled && c.keys.length > 0)
                      .map((c) => c.param).join(", ")})`
                  : " — all neutral"}</p>
              {/* I2 — graph selection context: the focused curve-graph
                  keyframe published by the Animation workspace. */}
              {selForGraph && (
                <p data-testid="assistant-graph-context">
                  Graph selection: <strong className="text-fg">
                    {selForGraph.param}</strong> key {selForGraph.keyId}
                  {selForGraph.count > 1
                    ? ` · ${selForGraph.count} keys selected` : ""}
                </p>
              )}
              <p className="text-faint">Viewing: {WORKSPACE_LABEL[tab] ?? tab}</p>
            </div>
          )}
        </section>

        {error && (
          <p role="alert" className="flex items-start gap-2 rounded border border-red-500/40 bg-red-500/10 px-2 py-1.5 text-red-300">
            <span className="min-w-0 flex-1">{error}</span>
            {staleError && (
              <button onClick={() => { setError(null);
                  refreshDetail().catch(() => {}); }}
                className="shrink-0 rounded border border-red-400/50 px-1.5 py-0.5 text-[9px] text-red-200 hover:text-white">
                Refresh</button>
            )}
          </p>
        )}
        {session.note && (
          <p className="rounded border border-teal/40 bg-teal/5 px-2 py-1.5 text-teal"
            data-testid="assistant-note">{session.note}</p>
        )}

        {/* I2-QM (R03) — substantive graph-context integration: the
            bounded governed actions that apply to the ACTUAL selected
            key (identity, interp, tangent modes, domain, pending
            state). Resolved requests pin the canonical target at
            interpret time; staged changes are disclosed, never
            mistaken for committed state. */}
        {clip && selForGraph && (
          <section className="rounded border border-line bg-card p-2"
            data-testid="assistant-graph">
            <h3 className="text-[10px] font-semibold uppercase text-faint">
              Graph selection
            </h3>
            {gctx ? (
              <div className="mt-1 space-y-1 text-muted">
                <p>
                  <strong className="text-fg">{gctx.sel.param}</strong>
                  {" key "}{gctx.key.id}
                  {" · frame "}{Number.isFinite(gctx.frame)
                    ? Math.round(gctx.frame * 100) / 100 : "—"}
                  {" · "}{gctx.channel.time_domain} domain
                  {gctx.sel.count > 1
                    ? ` · ${gctx.sel.count} keys selected` : ""}
                </p>
                <p>
                  interp <strong className="text-fg">{gctx.key.interp}</strong>
                  {" · tangents in:"}
                  {String((gctx.key.curve as Record<string, unknown>
                    | undefined)?.in &&
                    String(((gctx.key.curve as Record<string, unknown>)
                      .in as Record<string, unknown>).mode ?? "auto")
                    || "auto")}
                  {" out:"}
                  {String((gctx.key.curve as Record<string, unknown>
                    | undefined)?.out &&
                    String(((gctx.key.curve as Record<string, unknown>)
                      .out as Record<string, unknown>).mode ?? "auto")
                    || "auto")}
                  {gctx.unified ? " (unified)" : ""}
                </p>
                {gctx.pending && (
                  <p className="text-amber-300"
                    data-testid="assistant-graph-pending">
                    staged under the pending proposal — committed state
                    shown here; the proposal panel holds the staged
                    change
                  </p>
                )}
                {session.graphRequest &&
                    session.graphRequest.target.keyId !== gctx.key.id && (
                  <p className="text-amber-300"
                    data-testid="assistant-graph-diverged">
                    selection moved — the resolved request stays pinned
                    to key {session.graphRequest.target.keyId};
                    re-interpret to retarget
                  </p>
                )}
                <div className="flex flex-wrap gap-1 pt-0.5"
                  data-testid="assistant-graph-actions">
                  {gactions.map((a) => (
                    <button key={a.id} title={a.why}
                      onClick={() => {
                        const discarded = discardAssistantStaged();
                        patchSession({
                          graphRequest: {
                            label: a.label,
                            ops: a.ops as Record<string, unknown>[],
                            target: {
                              channelId: gctx.channel.id,
                              keyId: gctx.key.id,
                              param: gctx.sel.param },
                            count: a.ops.length },
                          note: discarded,
                          ...(discarded ? { stagedOpsJson: null } : {}) });
                      }}
                      aria-pressed={
                        session.graphRequest?.label === a.label &&
                        session.graphRequest.target.keyId === gctx.key.id}
                      className={clsx("rounded border px-2 py-0.5",
                        session.graphRequest?.label === a.label &&
                          session.graphRequest.target.keyId === gctx.key.id
                          ? "border-teal bg-teal/10 text-teal"
                          : "border-line text-muted hover:text-fg")}>
                      {a.label}
                    </button>
                  ))}
                </div>
                {session.graphRequest && (
                  <div className="rounded border border-line/60 bg-panel/50 p-2"
                    data-testid="assistant-graph-plan">
                    <p className="text-muted">
                      {session.graphRequest.label} — {`${
                        session.graphRequest.count}`} governed
                      op{session.graphRequest.count === 1 ? "" : "s"} on
                      key {session.graphRequest.target.keyId}
                      {" "}(channel {session.graphRequest.target.channelId})
                    </p>
                    <button disabled={busy}
                      onClick={() => previewOpsList(
                        session.graphRequest!.ops as AnimOp[])}
                      className="mt-1.5 rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                      data-testid="assistant-graph-preview">
                      Preview this graph edit
                    </button>
                  </div>
                )}
              </div>
            ) : (
              <p className="mt-1 text-muted">
                the published selection no longer matches a committed
                key — reselect in the curve graph
              </p>
            )}
          </section>
        )}

        {/* recommendations */}
        {clip && (
          <section className="rounded border border-line bg-card p-2"
            data-testid="assistant-recipes">
            <h3 className="text-[10px] font-semibold uppercase text-faint">
              Suggested animations
            </h3>
            <div className="mt-1.5 flex flex-wrap gap-1">
              {RECIPES.map((r) => (
                <button key={r.id}
                  onClick={() => pickRecipe(
                    session.recipeId === r.id ? null : r.id)}
                  aria-pressed={session.recipeId === r.id}
                  title={r.summary}
                  className={clsx("rounded border px-2 py-0.5",
                    session.recipeId === r.id
                      ? "border-teal bg-teal/10 text-teal"
                      : "border-line text-muted hover:text-fg")}>
                  {r.label}
                </button>
              ))}
            </div>
            {plan && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-plan">
                {plan.explain.map((l, i) => (
                  <p key={i} className="text-muted">{l}</p>
                ))}
                {plan.conflicts.map((l, i) => (
                  <p key={i} className="mt-1 text-amber-300">{l}</p>
                ))}
                {plan.issues.map((l, i) => (
                  <p key={i} className="mt-1 text-red-300">{l}</p>
                ))}
                {plan.ok && (
                  <button disabled={busy}
                    onClick={previewPlan}
                    className="mt-2 rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                    data-testid="assistant-preview">
                    Preview this animation
                  </button>
                )}
              </div>
            )}
            {/* AVEP-2-I4 — contextual preset recommendations, ranked
                against this clip's actual channels/extent; clicking
                pins a presetRequest (still preview→approval→commit). */}
            {presetRecs.length > 0 && (
              <div className="mt-2" data-testid="assistant-presets">
                <h4 className="text-[10px] font-semibold uppercase text-faint">
                  Suggested presets</h4>
                <ul className="mt-1 space-y-1">
                  {presetRecs.map(({ preset, reasons, suggested }) => (
                    <li key={preset.id}>
                      <button
                        onClick={() => stagePresetRequest(preset, {
                          duration: suggested.duration,
                          atFrame: suggested.atFrame })}
                        aria-pressed={
                          session.presetRequest?.presetId === preset.id}
                        title={preset.description}
                        className={clsx("w-full rounded border px-2 py-1 text-left",
                          session.presetRequest?.presetId === preset.id
                            ? "border-teal bg-teal/10 text-teal"
                            : "border-line text-muted hover:text-fg")}>
                        <span className="font-medium">{preset.name}</span>
                        <span className="ml-1 text-[9px] text-faint">
                          {preset.category} · {preset.scope}
                          {preset.template.channels.some((c) =>
                            c.keys.some((k) => k.interp === "bezier"))
                            ? " · advanced curve" : ""}</span>
                        <span className="mt-0.5 block text-[9px] text-faint">
                          {reasons[0]}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {session.presetRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-preset-plan">
                <p className="text-muted">
                  {session.presetRequest.label} — {`${
                    session.presetRequest.count}`} governed op
                  {session.presetRequest.count === 1 ? "" : "s"} pinned
                  at request time across {`${
                    session.presetRequest.count}`} clip
                  {session.presetRequest.count === 1 ? "" : "s"}</p>
                <button disabled={busy}
                  onClick={() => previewOpsList(
                    session.presetRequest!.ops as AnimOp[])}
                  className="mt-1.5 rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                  data-testid="assistant-preset-preview">
                  Preview this preset apply
                </button>
              </div>
            )}
          </section>
        )}

        {/* prompt overrides */}
        {clip && (
          <section className="rounded border border-line bg-card p-2"
            data-testid="assistant-prompt">
            <h3 className="text-[10px] font-semibold uppercase text-faint">
              Adjust with words
            </h3>
            <p className="mt-0.5 text-[9px] text-faint">
              Supported: “last 3 seconds” · “15% zoom” · “from the
              right” · “use linear” · “rotate 5 degrees” · “replace
              existing keys” · presets: “use a cinematic push-in over
              two seconds, increase scale by 15%, preserve existing
              rotation”. A prompt is a request, never an approval.
            </p>
            <div className="mt-1.5 flex gap-1">
              <input value={session.prompt}
                onChange={(e) => patchSession({ prompt: e.target.value })}
                onKeyDown={(e) => { if (e.key === "Enter") interpret(); }}
                aria-label="Assistant prompt"
                placeholder='e.g. "fade in over 2 seconds"'
                className="min-w-0 flex-1 rounded border border-line bg-panel px-2 py-1" />
              <button onClick={interpret}
                className="rounded border border-line px-2 py-1 text-muted hover:text-fg">
                Interpret
              </button>
            </div>
            {parsed && (
              <div className="mt-1.5 text-[10px]" data-testid="assistant-parse">
                {parsed.understood.map((u, i) => (
                  <p key={i} className="text-teal">✓ {u}</p>
                ))}
                {parsed.issues.map((u, i) => (
                  <p key={i} className="text-amber-300">⚠ {u}</p>
                ))}
              </div>
            )}
          </section>
        )}

        {/* staged proposal — approval applies the pinned preview */}
        {pending && (
          <section className="rounded border border-amber/50 bg-amber/5 p-2"
            data-testid="assistant-pending">
            <h3 className="font-semibold text-amber-200">
              Review — {pending.proposal.summary}
            </h3>
            {pending.workspace !== "assistant" && (
              <p className="mt-0.5 text-[10px] text-faint">
                Staged in {WORKSPACE_LABEL[pending.workspace] ??
                  pending.workspace} — shared proposal; approval
                applies the same pinned preview.
              </p>
            )}
            {drifted && (
              <p className="mt-1 text-[10px] text-amber-300">
                The staged request changed since this preview —
                preview again before applying.
              </p>
            )}
            {stale && (
              <p className="mt-1 text-[10px] text-amber-300">
                The timeline changed since this preview — a fresh
                preview is required before approval.
              </p>
            )}
            {(() => {
              /* I2-QM (R03) — a moved graph selection cannot redirect
               * the pinned ops; disclose the divergence honestly. */
              const stagedKeys = new Set(pending.ops
                .map((o) => String(o.key_id ?? ""))
                .filter((k) => k && k !== "null" && k !== "undefined"));
              return gctx && stagedKeys.size > 0 &&
                  !stagedKeys.has(gctx.key.id) ? (
                <p className="mt-1 text-[10px] text-amber-300"
                  data-testid="assistant-pending-diverged">
                  the graph selection moved to key {gctx.key.id} — this
                  proposal stays pinned to its staged keys
                </p>
              ) : null;
            })()}
            <ul className="mt-1 space-y-0.5 text-muted">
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
              <p key={i} className="mt-1 text-amber-300">{w}</p>
            ))}
            <div className="mt-2 flex gap-1">
              {stale || drifted ? (
                <button disabled={busy} onClick={rePreview}
                  className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40">
                  Preview again
                </button>
              ) : (
                <button disabled={busy} onClick={applyPending}
                  className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40">
                  Apply
                </button>
              )}
              <button disabled={busy}
                onClick={() => useApp.getState().setPendingEdit(null)}
                className="rounded border border-line px-2.5 py-1 text-muted">
                Discard
              </button>
            </div>
          </section>
        )}

        <p className="px-1 text-[9px] leading-snug text-faint">
          Honest scope: this assistant is deterministic and local —
          recipe rules plus a bounded phrase grammar. It cannot render
          previews, call external models, hold unrestricted
          conversations, or act on its own. Suggestions are not
          instructions; every change needs your explicit Apply.
        </p>
      </div>
    </aside>
  );
}
