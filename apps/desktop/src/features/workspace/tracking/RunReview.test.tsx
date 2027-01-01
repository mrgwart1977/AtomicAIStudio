/** AVEP-4-I4 — RunReview regression tests: the tracking-run
 * lifecycle (stage → queue → proposal review → governed apply) is
 * exercised against mocked bridge/api seams — no engine output ever
 * lands without proposal_sha + base-revision pinning, and jobs for
 * other projects or other targets never surface here.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor }
  from "@testing-library/react";
import { createElement } from "react";
import type { Job, TrackingTrackRow } from "../../../api/types";

const previewTrack = vi.fn();
const commitTrack = vi.fn();
vi.mock("../../../api/client", () => ({
  apiFetch: vi.fn(async () => ({})),
}));
vi.mock("../../../api/commands", () => ({
  commitCommand: vi.fn(), previewCommand: vi.fn(),
}));
vi.mock("../anim/trackBridge", async (importActual) => {
  const mod = await importActual<typeof import("../anim/trackBridge")>();
  return { ...mod,
    previewTrack: (...a: unknown[]) => previewTrack(...a),
    commitTrack: (...a: unknown[]) => commitTrack(...a) };
});

const TRACK: TrackingTrackRow = {
  id: "trk-1", contract: "atomic-track/v1", kind: "point",
  name: "hero", enabled: true, timeline_id: "tl1", clip_id: "c1",
  source_asset_id: "a1", revision: 3, created_at: "", updated_at: "",
  doc: {
    schema: "atomic-track/v1", track_id: "trk-1", kind: "point",
    name: "hero", enabled: true,
    method: { name: "ncc-template", template_px: 16,
      search_radius_px: 24, min_confidence: 0.55,
      occlude_confidence: 0.25, ambiguity_margin: 0.08,
      reacquire_frames: 8, interp: "linear", bridge_lost: false },
    source: { asset_id: "a1", sha256: "x", width: 160, height: 90,
      frames: 48, fps_num: 24, fps_den: 1 },
    clip_id: "c1", timeline_id: "tl1",
    anchor: { frame: 0, point: [80, 45] },
    observations: [], revision: 3, extension: {} } };

const JOB_OK: Job = {
  id: "job-1", project_id: "p1",
  adapter_id: "ops.track.run", status: "succeeded",
  progress: 1, message: "", error: null, created_at: "2026-01-01",
  result_json: { proposals: { "trk-1": {
    proposal_sha256: "deadbeefcafe0000", base_revision: 3,
    interval: { from_frame: 0, to_frame: 47 },
    observations: [{ frame: 1, kind: "observed", visible: true,
      confidence: 0.8, provenance: {}, point: [81, 46] }] } } },
} as unknown as Job;

const JOB_OTHER: Job = { ...JOB_OK, id: "job-9",
  project_id: "other-project" } as unknown as Job;
const JOB_FAIL: Job = { ...JOB_OK, id: "job-2",
  status: "failed", error: "engine exhausted",
  result_json: null } as unknown as Job;

const PROPOSAL = { summary: "apply 1 engine row",
                   warnings: [], effect: {}, command_type: "x" };

function mount(jobs: Record<string, Job>, track = TRACK) {
  const onStaged = vi.fn();
  const onChanged = vi.fn(async () => {});
  render(createElement(RunReview, {
    projectId: "p1", track, jobs, busy: false,
    onChanged, onStaged,
    runRequest: null, applyProposal: null,
    onApplyProposal: vi.fn(), onError: vi.fn() }));
  return { onStaged, onChanged };
}

import { RunReview } from "./RunReview";

beforeEach(() => { cleanup(); vi.clearAllMocks(); });

describe("RunReview — run lifecycle", () => {
  it("stages a track.run request through governed preview only",
     async () => {
    previewTrack.mockResolvedValue(PROPOSAL);
    const { onStaged } = mount({});
    fireEvent.click(screen.getByTestId("run-preview"));
    await waitFor(() => expect(onStaged).toHaveBeenCalled());
    const arg = onStaged.mock.calls[0][0];
    expect(arg.command).toBe("track.run");
    expect(arg.payload.track_ids).toEqual(["trk-1"]);
    expect(arg.payload.expected_revisions["trk-1"]).toBe(3);
    expect(commitTrack).not.toHaveBeenCalled();
  });

  it("surfaces a succeeded job's proposal with sha + base revision",
     () => {
    mount({ "job-1": JOB_OK });
    expect(screen.getByTestId("run-results").textContent)
      .toContain("deadbeefcafe0000".slice(0, 16));
    expect(screen.getByTestId("run-results").textContent)
      .toContain("base rev 3");
  });

  it("never surfaces another project's job", () => {
    mount({ "job-9": JOB_OTHER });
    expect(screen.queryByTestId("run-results")).toBeNull();
  });

  it("keeps failed jobs in the bounded history", () => {
    mount({ "job-2": JOB_FAIL });
    expect(screen.getByText(/job-2|engine exhausted/)).toBeTruthy();
  });

  it("batch run stages ONE atomic track.run over enabled targets",
     async () => {
    previewTrack.mockResolvedValue(PROPOSAL);
    const other = { ...TRACK, id: "trk-2", revision: 1,
      doc: { ...TRACK.doc, revision: 1,
             source: { ...TRACK.doc.source, frames: 40 } } };
    const onStaged = vi.fn();
    render(createElement(RunReview, {
      projectId: "p1", track: TRACK, jobs: {}, busy: false,
      onChanged: vi.fn(), onStaged,
      runRequest: null, applyProposal: null,
      onApplyProposal: vi.fn(), onError: vi.fn(),
      batchTracks: [TRACK, other,
                    { ...TRACK, id: "trk-3", enabled: false }] }));
    fireEvent.click(screen.getByTestId("run-batch-preview"));
    await waitFor(() => expect(onStaged).toHaveBeenCalled());
    const arg = onStaged.mock.calls[0][0];
    expect(arg.command).toBe("track.run");
    expect(arg.payload.track_ids).toEqual(["trk-1", "trk-2"]);
    expect(arg.payload.expected_revisions).toEqual(
      { "trk-1": 3, "trk-2": 1 });
    expect(arg.payload.to_frame).toBe(40);   // min shared extent
  });

  it("apply preview pins job id + proposal sha + current revision",
     async () => {
    previewTrack.mockResolvedValue(PROPOSAL);
    const onApplyProposal = vi.fn();
    render(createElement(RunReview, {
      projectId: "p1", track: TRACK, jobs: { "job-1": JOB_OK },
      busy: false, onChanged: vi.fn(), onStaged: vi.fn(),
      runRequest: null, applyProposal: null,
      onApplyProposal, onError: vi.fn() }));
    fireEvent.click(screen.getByTestId("run-results-preview"));
    await waitFor(() => expect(onApplyProposal).toHaveBeenCalled());
    const call = previewTrack.mock.calls[0];
    expect(call[1]).toBe("track.results.apply");
    expect(call[2]).toMatchObject({
      track_id: "trk-1", job_id: "job-1",
      expected_track_revision: 3,
      proposal_sha256: "deadbeefcafe0000" });
  });
});
