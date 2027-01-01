/** AVEP-4-I3 — governed tracking-camera inspector tests.
 *
 * Every mutation rides trackcamera.* via preview → approval → commit
 * pinned by expected_binding_revision; a refused commit re-syncs the
 * row so the next commit pins the fresh revision.
 */
import { cleanup, fireEvent, render, screen, waitFor }
  from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi }
  from "vitest";
import type {
  CameraRow, TimelineDetail, TrackCameraBindingRow,
  TrackCameraSpec, TrackingTrackRow,
} from "../../../api/types";

const SPEC: TrackCameraSpec = {
  version: 1,
  targets: [{ track_id: "trk-1", clip_id: "clip-1", weight: 1.0,
              priority: 0, required: true,
              anchor: { u: 0.5, v: 0.5 }, track_revision: 0 }],
  window: { from_frame: null, to_frame: null },
  composition: {
    preset: "center", anchor_u: 0.5, anchor_v: 0.5,
    offset_u: 0, offset_v: 0, offset_x: 0, offset_y: 0,
    headroom: { mode: "none", fraction: 0 },
    lead_room: { mode: "none", fraction: 0, direction: null },
    safe_margin_x: 0, safe_margin_y: 0, strength: 1,
  },
  smoothing: { tau_seconds: 0.0, dead_zone_w: 0, dead_zone_h: 0,
               damping: 0, max_speed: null, max_accel: null,
               axes: "both" },
  zoom: { enabled: false, occupancy: 0.6, padding: 0.15,
          min_zoom: null, max_zoom: null, tau_seconds: 0,
          dead_zone: 0, max_rate: null, max_accel: null },
  confidence: { min: 0 },
  loss: { policy: "hold_last", hold_max_frames: null,
          reacquire_frames: 0, min_valid_targets: 1,
          revision_policy: "report" },
  override: { enabled: false, dx: 0, dy: 0, zoom_scale: 1,
              contribution_enabled: true },
};

const ROW: TrackCameraBindingRow = {
  id: "bind-1", camera_id: "cam-1", timeline_id: "t1",
  contract: "trackcamera/v1", enabled: false,
  spec: SPEC, revision: 3, created_at: "t", updated_at: "t",
};

const CAM: CameraRow = {
  id: "cam-1", name: "Hero", contract: "cameraspec/v1",
  enabled: false, spec: {} as CameraRow["spec"],
  revision: 4, created_at: "t", updated_at: "t",
} as unknown as CameraRow;

const TRK: TrackingTrackRow = {
  id: "trk-1", name: "hero", enabled: true, clip_id: "clip-1",
} as unknown as TrackingTrackRow;

let bindingsInLib: TrackCameraBindingRow[] = [];
const commitBinding = vi.fn((_p: string, _t: string,
                             _pl: Record<string, unknown>) =>
    Promise.resolve({}));
const previewBinding = vi.fn(() =>
    Promise.resolve({ summary: "delete the binding", warnings: [] }));
vi.mock("./trackCameraBridge", async (importActual) => {
  const real = await importActual<typeof import("./trackCameraBridge")>();
  return {
    ...real,
    commitBinding: (...a: unknown[]) =>
      commitBinding(a[0] as string, a[1] as string,
        a[2] as Record<string, unknown>),
    previewBinding: (...a: unknown[]) => previewBinding(...a),
  };
});

vi.mock("../../../api/client", async (importActual) => {
  const real = await importActual<typeof import("../../../api/client")>();
  return {
    ...real,
    listTrackingCameras: () =>
      Promise.resolve(bindingsInLib.map((b) => ({ ...b,
        spec: JSON.parse(JSON.stringify(b.spec)) }))),
    listTracks: () => Promise.resolve([{ ...TRK }]),
    trackcameraEvalAt: () => Promise.resolve(null),
  };
});

vi.mock("../../../stores/appStore", () => ({
  useApp: (sel: (s: unknown) => unknown) => sel({
    currentProjectId: "p1",
    currentProject: () => ({ id: "p1", revision: 7 }),
    pendingEdit: null,
  }),
}));
import { useApp } from "../../../stores/appStore";
(useApp as unknown as { getState: () => unknown }).getState = () => ({
  currentProject: () => ({ id: "p1", revision: 7 }),
});

import { TrackCameraPanel } from "./TrackCameraPanel";

const DETAIL = {
  id: "t1", project_id: "p1", fps_num: 24, fps_den: 1,
  clips: [], tracks: [], crossfades: [], camera_assignments: [],
} as unknown as TimelineDetail;

beforeEach(() => {
  commitBinding.mockClear();
  previewBinding.mockClear();
  ROW.revision = 3; ROW.enabled = false;
  bindingsInLib = [{ ...ROW,
    spec: JSON.parse(JSON.stringify(ROW.spec)) }];
});
afterEach(() => cleanup());

const mount = () =>
  render(<TrackCameraPanel cam={CAM} detail={DETAIL} tlFrame={10}
    busy={false} onChanged={() => {}} />);

describe("TrackCameraPanel", () => {
  it("creates a disabled binding bound to the camera", async () => {
    bindingsInLib = [];
    mount();
    await waitFor(() => screen.getByTestId("trackcamera-create"));
    fireEvent.click(screen.getByTestId("trackcamera-create"));
    await waitFor(() => expect(commitBinding).toHaveBeenCalledTimes(1));
    const [type, payload] = [commitBinding.mock.calls[0][1],
                             commitBinding.mock.calls[0][2]];
    expect(type).toBe("trackcamera.create");
    expect(payload.camera_id).toBe("cam-1");
    expect(payload.enabled).toBeUndefined();
  });

  it("commits tcam.enable pinned by the current binding revision",
    async () => {
      mount();
      await waitFor(() => screen.getByTestId("trackcamera-enable-toggle"));
      fireEvent.click(screen.getByTestId("trackcamera-enable-toggle"));
      await waitFor(() => expect(commitBinding).toHaveBeenCalledTimes(1));
      const [type, payload] = [commitBinding.mock.calls[0][1],
                               commitBinding.mock.calls[0][2]];
      expect(type).toBe("trackcamera.ops");
      expect(payload.binding_id).toBe("bind-1");
      expect(payload.expected_binding_revision).toBe(3);
      expect(payload.operations).toEqual([
        { op: "tcam.enable" }]);
    });

  it("a refused commit re-syncs the row so the next commit pins the " +
     "fresh revision", async () => {
      mount();
      await waitFor(() => screen.getByTestId("trackcamera-enable-toggle"));
      commitBinding.mockRejectedValueOnce(new Error(
        "422: binding revision conflict (expected 3, actual 9)"));
      bindingsInLib[0].revision = 9;
      fireEvent.click(screen.getByTestId("trackcamera-enable-toggle"));
      await waitFor(() => screen.getByTestId("trackcamera-error"));
      fireEvent.click(screen.getByTestId("trackcamera-enable-toggle"));
      await waitFor(() => expect(commitBinding).toHaveBeenCalledTimes(2));
      expect(commitBinding.mock.calls[1][2].expected_binding_revision)
        .toBe(9);
    });

  it("delete flows through preview → apply", async () => {
    mount();
    await waitFor(() => screen.getByTestId("trackcamera-state"));
    fireEvent.click(screen.getByText("Delete…"));
    await waitFor(() =>
      screen.getByTestId("trackcamera-delete-proposal"));
    expect(previewBinding).toHaveBeenCalledWith(
      "p1", "trackcamera.delete",
      { binding_id: "bind-1", expected_binding_revision: 3 });
    fireEvent.click(screen.getByText("Apply delete"));
    await waitFor(() => expect(commitBinding).toHaveBeenCalledTimes(1));
    expect(commitBinding.mock.calls[0][1]).toBe("trackcamera.delete");
  });

  it("preset select stages tcam.preset through the ops pin", async () => {
    mount();
    await waitFor(() => screen.getByLabelText("Composition preset"));
    fireEvent.change(screen.getByLabelText("Composition preset"),
      { target: { value: "left_third" } });
    await waitFor(() => expect(commitBinding).toHaveBeenCalledTimes(1));
    expect(commitBinding.mock.calls[0][2].operations).toEqual([
      { op: "tcam.preset", preset: "left_third" }]);
  });

  it("loss-policy select stages tcam.loss", async () => {
    mount();
    await waitFor(() => screen.getByLabelText("Tracking-loss policy"));
    fireEvent.change(screen.getByLabelText("Tracking-loss policy"),
      { target: { value: "authored" } });
    await waitFor(() => expect(commitBinding).toHaveBeenCalledTimes(1));
    expect(commitBinding.mock.calls[0][2].operations).toEqual([
      { op: "tcam.loss", policy: "authored" }]);
  });

  it("renders live deterministic evaluation status", async () => {
    const client = await import("../../../api/client");
    vi.spyOn(client, "trackcameraEvalAt")
      .mockResolvedValue({
        frame: 10, resolution: {}, binding: null,
        evaluated: { status: "resolved",
          offset: [-12.5, 0], zoom: null, look_at: [40, 60],
          params: null, targets: [], flags: {
            held: false, reacquiring: false,
            authored_fallback: false, constrained: "none",
            point_only: true, stale: false },
          diagnostics: { window: 0, work: 1, truncated: false,
                         residual: null, notes: [] } },
      } as never);
    mount();
    await waitFor(() =>
      screen.getByTestId("trackcamera-eval-status"));
    expect(screen.getByTestId("trackcamera-eval-status").textContent)
      .toContain("resolved");
  });
});
