/** AVEP-4-I4 — TrackingPage mount + region tests (jsdom).
 *
 * The real component tree mounts against a mocked api layer: the
 * unified workspace shows the navigator, the observation canvas
 * (coordinate-canvas honesty while decode is unavailable), the
 * observation timeline, the context inspector, the run review and
 * the integrated masking + camera regions — all bound to the shared
 * selection fields.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor }
  from "@testing-library/react";
import { createElement } from "react";
import type { TrackingObservation } from "../../../api/types";

const apiFetch = vi.fn();
vi.mock("../../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
  fetchAssetObjectUrl: vi.fn(async () => null),
  fetchProxyObjectUrl: vi.fn(async () => null),
  fetchSegmentObjectUrl: vi.fn(async () => null),
  listAssetVersions: vi.fn(async () => [
    { id: "v1", media_json: { probe:
      { width: 160, height: 90, frames: 48 } } }]),
  listCameras: vi.fn(async () => [
    { id: "cam-1", name: "Cam A" }]),
  listProjectCommands: vi.fn(async () => []),
  listTracks: vi.fn(async () => [TRACK_ROW]),
  listClipMasks: vi.fn(async () => ({ masks: [] })),
  listTrackingCameras: vi.fn(async () => []),
  listCameraFollows: vi.fn(async () => []),
  listSpatialPaths: vi.fn(async () => []),
  trackEvalAt: vi.fn(async (_p: string, _t: string, f: number) =>
    ({ track_id: _t, frame: f, observation: OBS })),
  trackEvalRange: vi.fn(async (_p: string, _t: string) =>
    ({ track_id: _t, observations: [OBS] })),
  undoCommand: vi.fn(), redoCommand: vi.fn(),
  trackcameraEvalAt: vi.fn(async () => null),
  trackMapAt: vi.fn(async () => null),
}));
vi.mock("../../../api/commands", () => ({
  commitCommand: vi.fn(), previewCommand: vi.fn(),
}));

const OBS: TrackingObservation = {
  frame: 0, kind: "observed", visible: true, confidence: 0.9,
  provenance: {}, point: [80, 45] };
const TRACK_ROW = {
  id: "trk-1", contract: "atomic-track/v1", kind: "point",
  name: "hero", enabled: true, timeline_id: "tl1", clip_id: "c1",
  source_asset_id: "a1", revision: 1, created_at: "", updated_at: "",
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
    observations: [OBS], revision: 1, extension: {} } };

const TIMELINE = { id: "tl1", name: "Cut 1",
  fps_num: 24, fps_den: 1 };
const DETAIL = { id: "tl1", name: "Cut 1", fps_num: 24, fps_den: 1,
  camera_assignments: [], spatial_path_id: null,
  tracks: [{ id: "lane-v1", kind: "video", name: "V1",
    visible: true }],
  clips: [{
    id: "c1", project_id: "p1", timeline_id: "tl1",
    track_id: "lane-v1", start_frames: 0, position: 0,
    source_asset_id: "a1", source_version_id: "v1",
    source_sha256: "x", in_frame: 0, out_frame: 48,
    src_frames: 48, src_fps_num: 24, src_fps_den: 1,
    src_duration_s: 2, src_has_audio: false, gain_db: 0,
    fade_in_units: 0, fade_in_curve: "linear", fade_out_units: 0,
    fade_out_curve: "linear", automation_json: "[]",
    automation_interp: "linear", animation: null }] };

const store: Record<string, unknown> = {
  currentProjectId: "p1",
  currentProject: () => ({ id: "p1", revision: 3 }),
  projects: [{ id: "p1", revision: 3, status: "active", name: "P" }],
  jobs: {},
  editTimelineId: "tl1",
  editClipId: "c1",
  editFrame: 0,
  editTrackId: "trk-1",
  editMaskId: null,
  trackingWsFilter: null,
  pendingTrackingEdit: null,
  selectEditTimeline: vi.fn(), selectEditClip: vi.fn(),
  setEditFrame: vi.fn(), selectEditTrack: vi.fn(),
  selectEditMask: vi.fn(),
  setTrackingWsFilter: vi.fn(),
  setPendingTrackingEdit: vi.fn(),
  refreshProjectData: vi.fn(async () => {}),
};
vi.mock("../../../stores/appStore", () => {
  const useApp = (sel: (s: unknown) => unknown) => sel(store);
  useApp.getState = () => store;
  return { useApp };
});

import { TrackingPage } from "./TrackingPage";

beforeEach(() => {
  cleanup();
  vi.clearAllMocks();
  apiFetch.mockImplementation(async (url: string) => {
    if (url === "/api/projects/p1/timelines") return [TIMELINE];
    if (url === "/api/projects/p1/timelines/tl1") return DETAIL;
    throw new Error(`unexpected fetch ${url}`);
  });
});

describe("TrackingPage — unified workspace regions", () => {
  it("mounts all regions bound to the shared selection", async () => {
    render(createElement(TrackingPage));
    await waitFor(() =>
      expect(screen.getByTestId("tracking-page")).toBeTruthy());
    expect(screen.getByTestId("track-nav")).toBeTruthy();
    expect(screen.getByTestId("obs-canvas")).toBeTruthy();
    expect(screen.getByTestId("obs-timeline")).toBeTruthy();
    expect(screen.getByTestId("track-inspector")).toBeTruthy();
    expect(screen.getByTestId("run-review")).toBeTruthy();
    expect(screen.getByTestId("tracking-lower")).toBeTruthy();
    expect(screen.getByTestId("track-clip-select")).toBeTruthy();
  });

  it("lists the clip-bound target with its scope badge", async () => {
    render(createElement(TrackingPage));
    await waitFor(() =>
      expect(screen.getByTestId("nav-target-trk-1")).toBeTruthy());
    const row = screen.getByTestId("nav-target-trk-1");
    expect(row.textContent).toContain("hero");
    expect(row.textContent).toContain("clip");
  });

  it("shows the governed journal region", async () => {
    render(createElement(TrackingPage));
    await waitFor(() =>
      expect(screen.getByText(/governed journal/)).toBeTruthy());
  });

  /* AVEP-4-I4-F06 regression: the eval-at and eval-range effects used
   * to share one sequence counter — the range effect's later increment
   * dropped every eval-at result, so evalObs stayed empty and no
   * canvas overlay/inspector obs ever materialised. The inspector's
   * track-obs region only renders once evalObs carries a row. */
  it("per-frame eval lands — inspector shows the evaluated obs",
    async () => {
      render(createElement(TrackingPage));
      await waitFor(() =>
        expect(screen.getByTestId("track-obs")).toBeTruthy());
      const el = screen.getByTestId("track-obs");
      expect(el.textContent).toContain("observed");
      expect(el.textContent).toContain("(80, 45)");
    });
});
