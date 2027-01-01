/** AVEP-4-I4 — tracking-run review surface.
 *
 * One bounded surface for the whole run lifecycle: stage a
 * track.run / track.retrack request (preview → approval → queue),
 * watch the live job with progress + cancel, review the succeeded
 * job's proposal and apply it through governed
 * track.results.apply (sha + base-revision pinned — the committed
 * state is never approximated). Failed/cancelled jobs remain visible
 * in the bounded history. Engine output lands as proposals only —
 * applying replaces auto rows in the interval and never touches
 * manual corrections.
 */
import { useMemo, useState } from "react";
import { apiFetch } from "../../../api/client";
import type {
  CommandProposal, Job, TrackingObservation,
  TrackingTrackRow,
} from "../../../api/types";
import {
  commitTrack, previewTrack, trackApplyPayload, trackRunPayload,
  trackRetrackPayload,
} from "../anim/trackBridge";

interface RunProposal {
  proposal_sha256?: string;
  base_revision?: number;
  interval?: { from_frame: number; to_frame: number };
  observations?: TrackingObservation[];
}

export function RunReview({
  projectId, track, jobs, busy, onChanged, onStaged, runRequest,
  applyProposal, onApplyProposal, onError, batchTracks,
}: {
  projectId: string;
  track: TrackingTrackRow | null;
  /** Enabled in-scope targets eligible for a batch track.run —
   * one atomic command, revision-checked per target. */
  batchTracks?: TrackingTrackRow[];
  jobs: Record<string, Job>;
  busy: boolean;
  onChanged: () => Promise<unknown> | void;
  /** Stage a request card: (command, payload, proposal). */
  onStaged: (r: { command: "track.run" | "track.retrack";
                  payload: Record<string, unknown>;
                  proposal: CommandProposal } | null) => void;
  runRequest: { command: "track.run" | "track.retrack";
                payload: Record<string, unknown>;
                proposal: CommandProposal } | null;
  applyProposal: CommandProposal | null;
  onApplyProposal: (p: CommandProposal | null) => void;
  onError: (m: string | null) => void;
}) {
  const [localBusy, setLocalBusy] = useState(false);
  const dis = busy || localBusy;

  /* Tracking jobs for THIS target — newest first (bounded history). */
  const trackJobs = useMemo(() => {
    const rows = Object.values(jobs)
      .filter((j) => j.adapter_id === "ops.track.run"
        && j.project_id === projectId)
      .sort((a, b) => b.created_at.localeCompare(a.created_at));
    return rows.filter((j) => {
      const pr = (j.result_json?.proposals as
        Record<string, RunProposal> | undefined)?.[track?.id ?? ""];
      return pr !== undefined
        || j.status === "queued" || j.status === "running";
    }).slice(0, 8);
  }, [jobs, projectId, track?.id]);

  /* Failed/cancelled runs carry no proposal row — the bounded
   * history lists this project's track-run failures (project-scoped,
   * honestly labelled by job id — never claimed to be this target). */
  const failedJobs = useMemo(() => Object.values(jobs)
    .filter((j) => j.adapter_id === "ops.track.run"
      && j.project_id === projectId
      && (j.status === "failed" || j.status === "cancelled"))
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
    .slice(0, 4), [jobs, projectId]);

  const activeJob = trackJobs.find(
    (j) => j.status === "queued" || j.status === "running");
  const pendingProposal = useMemo(() => {
    if (!track) return null;
    for (const j of trackJobs) {
      if (j.status !== "succeeded") continue;
      const pr = (j.result_json?.proposals as
        Record<string, RunProposal> | undefined)?.[track.id];
      if (pr?.proposal_sha256) return { job: j, proposal: pr };
    }
    return null;
  }, [trackJobs, track]);

  const previewRun = async (retrack: boolean) => {
    if (!track) return;
    onError(null); setLocalBusy(true);
    try {
      const payload = retrack
        ? trackRetrackPayload({ trackId: track.id,
            fromFrame: 0, toFrame: track.doc.source.frames,
            direction: "forward",
            expectedTrackRevision: track.revision })
        : trackRunPayload({ trackIds: [track.id],
            fromFrame: 0, toFrame: track.doc.source.frames,
            direction: "forward",
            expectedRevisions: { [track.id]: track.revision } });
      const proposal = await previewTrack(projectId,
        retrack ? "track.retrack" : "track.run", payload);
      onStaged({ command: retrack ? "track.retrack" : "track.run",
                 payload, proposal });
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally { setLocalBusy(false); }
  };

  /* Package J — supported batch op: ONE atomic track.run over all
   * enabled in-scope targets, per-target expected revisions. No
   * cross-clip manufacture — the canonical command accepts the
   * target list; conflicts surface as governed refusals. */
  const previewBatchRun = async () => {
    const targets = (batchTracks ?? []).filter((t) => t.enabled);
    if (targets.length < 2) return;
    onError(null); setLocalBusy(true);
    try {
      const frames = Math.min(
        ...targets.map((t) => t.doc.source.frames));
      const payload = trackRunPayload({
        trackIds: targets.map((t) => t.id),
        fromFrame: 0, toFrame: frames,
        direction: "forward",
        expectedRevisions: Object.fromEntries(
          targets.map((t) => [t.id, t.revision])) });
      const proposal = await previewTrack(
        projectId, "track.run", payload);
      onStaged({ command: "track.run", payload, proposal });
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally { setLocalBusy(false); }
  };
  const batchCount = (batchTracks ?? []).filter(
    (t) => t.enabled).length;

  const queueRun = async () => {
    if (!runRequest) return;
    setLocalBusy(true);
    try {
      await commitTrack(projectId, runRequest.command,
        runRequest.payload);
      onStaged(null);
      await onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally { setLocalBusy(false); }
  };

  const reviewApply = async () => {
    if (!track || !pendingProposal) return;
    onError(null); setLocalBusy(true);
    try {
      onApplyProposal(await previewTrack(projectId,
        "track.results.apply",
        trackApplyPayload({
          trackId: track.id, jobId: pendingProposal.job.id,
          expectedTrackRevision: track.revision,
          proposalSha256:
            pendingProposal.proposal.proposal_sha256! })));
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally { setLocalBusy(false); }
  };

  const applyResults = async () => {
    if (!track || !pendingProposal || !applyProposal) return;
    setLocalBusy(true);
    try {
      await commitTrack(projectId, "track.results.apply",
        trackApplyPayload({
          trackId: track.id, jobId: pendingProposal.job.id,
          expectedTrackRevision: track.revision,
          proposalSha256:
            pendingProposal.proposal.proposal_sha256! }));
      onApplyProposal(null);
      await onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally { setLocalBusy(false); }
  };

  if (!track) {
    return (
      <div data-testid="run-review"
           className="rounded border border-line bg-panel p-2">
        <h4 className="text-[11px] font-semibold uppercase
                       tracking-wide text-faint">tracking runs</h4>
        <p className="mt-0.5 text-[10px] text-faint">
          select a target to stage a run, retrack or review
          proposals</p>
      </div>
    );
  }

  return (
    <div data-testid="run-review"
         className="flex flex-col gap-1.5">
      <div className="rounded border border-line bg-panel p-2">
        <h4 className="text-[11px] font-semibold uppercase
                       tracking-wide text-faint">tracking runs</h4>
        <div className="mt-1 flex gap-1">
          <button type="button" disabled={dis}
                  data-testid="run-preview"
                  className="flex-1 rounded border border-action
                             bg-action/20 px-1 py-0.5 text-[11px]
                             text-fg disabled:opacity-40"
                  onClick={() => void previewRun(false)}>
            run full interval…</button>
          <button type="button" disabled={dis || batchCount < 2}
                  data-testid="run-batch-preview"
                  title={batchCount < 2
                    ? "needs ≥2 enabled in-scope targets"
                    : `one atomic run over ${batchCount} enabled targets`}
                  className="flex-1 rounded border border-line px-1
                             py-0.5 text-[11px] text-muted
                             hover:text-fg disabled:opacity-40"
                  onClick={() => void previewBatchRun()}>
            run all ({batchCount})…</button>
          <button type="button" disabled={dis}
                  data-testid="retrack-preview"
                  className="flex-1 rounded border border-line px-1
                             py-0.5 text-[11px] text-muted
                             hover:text-fg disabled:opacity-40"
                  onClick={() => void previewRun(true)}>
            retrack interval…</button>
        </div>
        {runRequest && (
          <div className="mt-1 rounded border border-teal/40 bg-card
                          p-1.5 text-[11px]"
               data-testid="run-proposal">
            <p className="text-teal">{runRequest.proposal.summary}</p>
            {runRequest.proposal.warnings.map((w, i) => (
              <p key={i} className="mt-0.5 text-amber-200">⚠ {w}</p>))}
            <p className="mt-0.5 text-[9px] text-faint">
              The job writes a proposal only — review and apply to
              commit engine rows.</p>
            <div className="mt-1 flex gap-1">
              <button type="button" disabled={dis}
                      className="rounded bg-teal/80 px-2 py-0.5
                                 text-ink disabled:opacity-40"
                      onClick={() => void queueRun()}>
                queue job</button>
              <button type="button"
                      className="rounded border border-line px-2
                                 py-0.5 text-muted"
                      onClick={() => onStaged(null)}>cancel</button>
            </div>
          </div>
        )}
      </div>

      {activeJob && (
        <div className="rounded border border-line bg-panel p-2
                        text-[11px]" data-testid="run-active">
          <span className="text-muted">
            job {activeJob.id.slice(-6)} — {activeJob.status}{" "}
            {Math.round((activeJob.progress ?? 0) * 100)}%
            {activeJob.message ? ` · ${activeJob.message}` : ""}</span>
          <div className="mt-1 h-1.5 rounded bg-card">
            <div className="h-full rounded bg-teal"
                 style={{ width: `${Math.round(
                   (activeJob.progress ?? 0) * 100)}%` }}/>
          </div>
          <button type="button" disabled={dis}
                  className="mt-1 rounded border border-line px-2
                             py-0.5 text-muted hover:text-danger
                             disabled:opacity-40"
                  data-testid="run-cancel"
                  onClick={() => void apiFetch(
                    `/api/jobs/${activeJob.id}/cancel`,
                    { method: "POST" }).catch((e) => onError(
                      e instanceof Error ? e.message : String(e)))}>
            cancel job</button>
        </div>
      )}

      {pendingProposal && !activeJob && (
        <div className="rounded border border-sky-400/40 bg-panel p-2
                        text-[11px]" data-testid="run-results">
          <p className="text-sky-300">
            proposal from job {pendingProposal.job.id.slice(-6)} —{" "}
            {pendingProposal.proposal.observations?.length ?? 0}{" "}
            engine rows over {pendingProposal.proposal.interval
              ?.from_frame}–{pendingProposal.proposal.interval
              ?.to_frame}</p>
          <p className="mt-0.5 font-mono text-[9px] text-faint">
            sha256 {pendingProposal.proposal.proposal_sha256
              ?.slice(0, 16)}… · base rev{" "}
            {pendingProposal.proposal.base_revision}</p>
          <p className="mt-0.5 text-[9px] text-faint">
            Applying replaces only auto rows in the interval —
            manual corrections and out-of-interval rows are never
            touched.</p>
          <button type="button" disabled={dis}
                  className="mt-1 rounded bg-action px-2 py-0.5
                             text-ink disabled:opacity-40"
                  data-testid="run-results-preview"
                  onClick={() => void reviewApply()}>
            review apply…</button>
          {applyProposal && (
            <div className="mt-1 rounded border border-teal/40
                            bg-card p-1.5"
                 data-testid="run-apply-proposal">
              <p className="text-teal">{applyProposal.summary}</p>
              {applyProposal.warnings.map((w, i) => (
                <p key={i} className="mt-0.5 text-amber-200">⚠ {w}</p>))}
              <div className="mt-1 flex gap-1">
                <button type="button" disabled={dis}
                        className="rounded bg-teal/80 px-2 py-0.5
                                   text-ink disabled:opacity-40"
                        data-testid="run-apply-commit"
                        onClick={() => void applyResults()}>
                  apply results</button>
                <button type="button"
                        className="rounded border border-line px-2
                                   py-0.5 text-muted"
                        onClick={() => onApplyProposal(null)}>
                  cancel</button>
              </div>
            </div>
          )}
        </div>
      )}

      {failedJobs.length > 0 && (
        <div className="rounded border border-line bg-panel p-2
                        text-[10px]" data-testid="run-history">
          <h4 className="font-semibold uppercase tracking-wide
                         text-faint">job history</h4>
          {failedJobs.map((j) => (
            <p key={j.id} className="mt-0.5 text-muted">
              {j.id.slice(-6)} · {j.status}
              {j.error ? ` — ${j.error}` : ""}</p>
          ))}
        </div>
      )}
    </div>
  );
}
