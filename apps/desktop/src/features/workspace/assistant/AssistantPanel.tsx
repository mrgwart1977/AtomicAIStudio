import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import clsx from "clsx";
import { apiFetch } from "../../../api/client";
import type { TimelineClip, TimelineDetail } from "../../../api/types";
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

  const clip: TimelineClip | null = detail?.clips.find(
    (c) => c.id === clipId) ?? null;
  const extent = clip ? clipTlExtent(clip, detail!) : 0;
  const fps = detail ? detail.fps_num / detail.fps_den : 0;
  const clipLocal = clip ? frame - clip.start_frames : 0;

  const plan = useMemo(() => {
    if (!session.recipeId || !clip || !detail) return null;
    return planRecipe(session.recipeId as RecipeId,
      { clip, detail, extent }, session.overrides as Overrides);
  }, [session.recipeId, session.overrides, clip, detail, extent]);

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
    patchSession({ recipeId: id, note: discarded,
      ...(discarded ? { stagedOpsJson: null } : {}) });
  };

  const previewPlan = () => {
    if (!project || !detail || !plan || !plan.ok || !plan.ops.length) {
      return;
    }
    setError(null); setBusy(true);
    void previewOps(project.id, plan.ops as AnimOp[], detail)
      .then((proposal) => {
        const ops = plan.ops as AnimOp[];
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
    if (!session.prompt.trim()) return;
    const p = parseIntent(session.prompt, fps || 24);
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
              {graphSel && graphSel.clipId === clip.id &&
                  graphSel.timelineId === detail.id && (() => {
                const gch = clip.animation?.channels.find(
                  (c) => c.id === graphSel.channelId);
                const gk = gch?.keys.find((k) => k.id === graphSel.keyId);
                const sideMode = (s: string) => {
                  const c = gk?.curve as Record<string, unknown> | null;
                  const sd = c?.[s] as Record<string, unknown> | null;
                  return String(sd?.mode ?? "auto");
                };
                return (
                  <p data-testid="assistant-graph-context">
                    Graph selection: <strong className="text-fg">
                      {graphSel.param}</strong> key {graphSel.keyId}
                    {gk ? ` · ${gk.interp}` : ""}
                    {gk ? ` · tangents in:${sideMode("in")}` +
                      ` out:${sideMode("out")}` : ""}
                    {` · ${gch?.time_domain ?? "?"} domain`}
                    {graphSel.count > 1
                      ? ` · ${graphSel.count} keys selected` : ""}
                  </p>
                );
              })()}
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
              existing keys”. A prompt is a request, never an approval.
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
