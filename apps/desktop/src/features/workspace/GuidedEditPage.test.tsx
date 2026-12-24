// AVEP-1-I4 — Guided Edit workspace: bounded step-by-step editing —
// shared edit target, always-preview approvals, governed commands.
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup, fireEvent, render, screen, waitFor,
} from "@testing-library/react";
import { createElement } from "react";
import { GuidedEditPage } from "./GuidedEditPage";

const apiFetch = vi.fn();
const commitCommand = vi.fn();
const previewCommand = vi.fn();

vi.mock("../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
}));
vi.mock("../../api/commands", () => ({
  commitCommand: (...a: unknown[]) => commitCommand(...a),
  previewCommand: (...a: unknown[]) => previewCommand(...a),
}));

const PROJECT = { id: "p1", revision: 7, name: "Demo", status: "active" };
let CURRENT: typeof PROJECT | null = PROJECT;
const EDIT = {
  timelineId: null as string | null,
  clipId: null as string | null,
  clipIds: [] as string[],
  trackId: null as string | null,
  frame: 0,
  pending: null as PendingEditProposal | null,
};
const EDIT_ACTIONS = {
  selectEditTimeline: (id: string | null) => {
    if (EDIT.timelineId !== id) {
      EDIT.timelineId = id; EDIT.clipId = null; EDIT.clipIds = [];
      EDIT.trackId = null; EDIT.frame = 0;
    }
  },
  selectEditClip: (id: string | null) => { EDIT.clipId = id; },
  selectEditClips: (ids: string[]) => { EDIT.clipIds = ids; },
  selectEditTrack: (id: string | null) => { EDIT.trackId = id; },
  setEditFrame: (f: number) => { EDIT.frame = f; },
  setPendingEdit: (p: PendingEditProposal | null) => {
    EDIT.pending = p;
  },
};
vi.mock("../../stores/appStore", () => ({
  useApp: (sel: (s: unknown) => unknown) => sel({
    currentProject: () => CURRENT,
    refreshProjectData: () => Promise.resolve(),
    currentProjectId: "p1",
    editTimelineId: EDIT.timelineId,
    editClipId: EDIT.clipId,
    editClipIds: EDIT.clipIds,
    editTrackId: EDIT.trackId,
    editFrame: EDIT.frame,
    pendingEdit: EDIT.pending,
    editBatchDraft: null,
    ...EDIT_ACTIONS,
  }),
}));
import { useApp } from "../../stores/appStore";
import type { PendingEditProposal } from "../../stores/appStore";
(useApp as unknown as { getState: () => unknown }).getState = () => ({
  currentProject: () => CURRENT,
  currentProjectId: "p1",
  editTimelineId: EDIT.timelineId,
  editClipId: EDIT.clipId,
  editClipIds: EDIT.clipIds,
  editTrackId: EDIT.trackId,
  editFrame: EDIT.frame,
  pendingEdit: EDIT.pending,
  editBatchDraft: null,
  ...EDIT_ACTIONS,
});

const TL = {
  id: "t1", project_id: "p1", name: "Cut 1", description: "",
  fps_num: 24, fps_den: 1, status: "active", revision: 3,
  created_at: "t", updated_at: "t",
};
const CLIP = {
  id: "c1", project_id: "p1", timeline_id: "t1", track_id: "v1",
  start_frames: 0, position: 0, source_asset_id: "a1",
  source_version_id: "v1", source_sha256: "s", in_frame: 0,
  out_frame: 48, src_frames: 48, src_fps_num: 24, src_fps_den: 1,
  src_duration_s: 2, src_has_audio: true, gain_db: 0,
  fade_in_units: 0, fade_in_curve: "linear", fade_out_units: 0,
  fade_out_curve: "linear", automation_json: "[]",
  automation_interp: "linear", shot_id: null, scene_id: null,
  created_at: "t",
  animation: { version: 1, channels: [
    { id: "ch-pos", param: "pos_x", time_domain: "clip_local",
      enabled: true, static_value: null, origin_tl_frames: 0,
      keys: [{ id: "k0", frame: 0, value: 0, interp: "linear" }] },
  ] },
};
const TL2 = { ...TL, id: "t2", name: "Cut 2", revision: 1 };

function route(url: string) {
  if (url.endsWith("/timelines")) return Promise.resolve([TL]);
  if (url.includes("/timelines/t1")) {
    return Promise.resolve({
      ...TL, tracks: [], clips: [CLIP], crossfades: [],
      total_duration_s: 2, undo_label: "Set transform", redo_label: null });
  }
  return Promise.resolve(null);
}

async function pickClip() {
  fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
  fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
}

describe("GuidedEditPage", () => {
  beforeEach(() => {
    cleanup(); vi.clearAllMocks(); CURRENT = PROJECT;
    EDIT.timelineId = null; EDIT.clipId = null; EDIT.frame = 0;
    EDIT.clipIds = []; EDIT.trackId = null; EDIT.pending = null;
    apiFetch.mockImplementation(route);
    commitCommand.mockResolvedValue({ revision: 8 });
    previewCommand.mockResolvedValue({
      summary: "Set transform value",
      resolved_anim: { operations: [{
        op: "transform.set", clip_id: "c1", action: "transform.set",
        changes: [{ param: "pos_x", before: null, after: 5,
                    channel_created: true, static_only: true }],
      }], clips: ["c1"] },
      affected: [], warnings: [],
    });
  });

  it("walks the stepper: timeline → clip → previewed action → apply", async () => {
    render(createElement(GuidedEditPage));
    await pickClip();
    fireEvent.change(screen.getByLabelText("Transform value"),
      { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button",
      { name: "Set the pos_x value…" }));
    await screen.findByTestId("guided-pending");
    expect(previewCommand).toHaveBeenCalledWith(
      "p1", "timeline.transform.set", expect.objectContaining({
        clip_id: "c1", values: { pos_x: 5 },
        expected_timeline: { id: "t1", revision: 3 } }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "timeline.transform.set", expect.objectContaining({
        clip_id: "c1",
        expected_timeline: { id: "t1", revision: 3 } }), "timeline"));
    await screen.findByTestId("guided-done");
    // the shared context carries the guided edit target
    expect(EDIT.timelineId).toBe("t1");
    expect(EDIT.clipId).toBe("c1");
  });

  it("keyframes a property at the playhead through anim.set", async () => {
    render(createElement(GuidedEditPage));
    await pickClip();
    EDIT.frame = 24; // playhead seeded mid-clip via the shared field
    fireEvent.change(screen.getByLabelText("Playhead frame"),
      { target: { value: "24" } });
    fireEvent.change(screen.getByLabelText("Transform value"),
      { target: { value: "9" } });
    fireEvent.click(screen.getByRole("button",
      { name: "Keyframe pos_x at the playhead…" }));
    await screen.findByTestId("guided-pending");
    expect(previewCommand).toHaveBeenCalledWith(
      "p1", "timeline.anim.set", expect.objectContaining({
        clip_id: "c1", param: "pos_x", frame: 24, value: 9,
        interp: "linear",
        expected_timeline: { id: "t1", revision: 3 } }));
  });

  it("channel toggle previews anim.enable", async () => {
    render(createElement(GuidedEditPage));
    await pickClip();
    fireEvent.click(screen.getByRole("button",
      { name: "Turn the pos_x channel off…" }));
    await screen.findByTestId("guided-pending");
    expect(previewCommand).toHaveBeenCalledWith(
      "p1", "timeline.anim.enable", expect.objectContaining({
        clip_id: "c1", channel_id: "ch-pos", enabled: false,
        expected_timeline: { id: "t1", revision: 3 } }));
  });

  it("undo rides the pinned path", async () => {
    render(createElement(GuidedEditPage));
    await pickClip();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "timeline.undo", {
        timeline_id: "t1",
        expected_timeline: { id: "t1", revision: 3 } }, "timeline"));
  });

  it("a staged proposal is parked on timeline switch and restored on return", async () => {
    apiFetch.mockImplementation((url: string) => {
      if (url.endsWith("/timelines"))
        return Promise.resolve([TL, TL2]);
      if (url.includes("/timelines/t2")) {
        return Promise.resolve({ ...TL2, tracks: [], clips: [],
          crossfades: [], total_duration_s: 0,
          undo_label: null, redo_label: null });
      }
      if (url.includes("/timelines/t1")) {
        return Promise.resolve({ ...TL, tracks: [], clips: [CLIP],
          crossfades: [], total_duration_s: 2,
          undo_label: "Set transform", redo_label: null });
      }
      return Promise.resolve(null);
    });
    render(createElement(GuidedEditPage));
    await pickClip();
    fireEvent.change(screen.getByLabelText("Transform value"),
      { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button",
      { name: "Set the pos_x value…" }));
    await screen.findByTestId("guided-pending");
    // switching timelines parks the proposal — the envelope stays in
    // the store while the panel leaves the view
    fireEvent.click(screen.getByRole("button", { name: /Cut 2/ }));
    await waitFor(() =>
      expect(screen.queryByTestId("guided-pending")).toBeNull());
    expect(EDIT.pending?.timelineId).toBe("t1");
    // returning restores the same pinned proposal — no re-preview
    previewCommand.mockClear();
    fireEvent.click(screen.getByRole("button", { name: /Cut 1/ }));
    const panel = await screen.findByTestId("guided-pending");
    expect(panel.textContent).toMatch(/Set transform value/);
    expect(previewCommand).not.toHaveBeenCalled();
  });
});
