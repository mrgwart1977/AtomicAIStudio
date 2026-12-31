// AVEP-1-I4 — Animation workspace: authoritative clip.animation read,
// channel lanes + keyframe inspector over the nine governed commands,
// preview→apply for destructive edits, undo/redo, stale refresh.
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup, fireEvent, render, screen, waitFor,
} from "@testing-library/react";
import { act, createElement } from "react";
import { AnimationPage } from "./AnimationPage";

const apiFetch = vi.fn();
const commitCommand = vi.fn();
const previewCommand = vi.fn();

vi.mock("../../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
  listSpatialPaths: () => Promise.resolve([]),
  listCameras: () => Promise.resolve([]),
  /* AVEP-4-I1 — the TrackPanel's library + probe reads (empty:
   * no tracking rows staged in these tests). */
  listTracks: () => Promise.resolve([]),
  listAssetVersions: () => Promise.resolve([]),
  /* AVEP-4-I2 — the MaskPanel's stack + eval reads (empty: no
   * mask rows staged in these tests). */
  listClipMasks: (_p: string, cid: string) => Promise.resolve(
    { clip_id: cid, masks: [],
      stack: { contract: "maskstack/v1", masks: [] } }),
  /* I2-Q1 — the panel's journal read for governed undo/redo
   * (empty journal: no mask commands staged). */
  listProjectCommands: () => Promise.resolve([]),
}));
vi.mock("../../../api/commands", () => ({
  commitCommand: (...a: unknown[]) => commitCommand(...a),
  previewCommand: (...a: unknown[]) => previewCommand(...a),
}));

const PROJECT = { id: "p1", revision: 7, name: "Demo", status: "active" };
let CURRENT: typeof PROJECT | null = PROJECT;
// A real-enough shared store — the page is exercised against the same
// edit context the other workspaces use.
const EDIT = {
  timelineId: null as string | null,
  clipId: null as string | null,
  clipIds: [] as string[],
  trackId: null as string | null,
  frame: 0,
  pending: null as PendingEditProposal | null,
  batchDraft: null as
    { timelineId: string; ops: Record<string, unknown>[] } | null,
  graphSel: null as {
    timelineId: string; clipId: string; channelId: string;
    keyId: string; param: string; count: number;
    keys: { channelId: string; keyId: string; param: string }[];
  } | null,
};
const EDIT_ACTIONS = {
  // Timeline switch clears clip/track/frame but preserves the
  // timeline-pinned pending/draft envelopes — mirroring appStore.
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
  setEditBatchDraft: (
    d: { timelineId: string; ops: Record<string, unknown>[] } | null,
  ) => { EDIT.batchDraft = d; },
  setEditGraphSel: (s: typeof EDIT.graphSel) => {
    EDIT.graphSel = s;
  },
  setWorkspaceTab: vi.fn(),
};
vi.mock("../../../stores/appStore", () => ({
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
    editBatchDraft: EDIT.batchDraft,
    editGraphSel: EDIT.graphSel,
    previewProxyProfile: null,
    jobs: {},
    ...EDIT_ACTIONS,
  }),
}));
import { useApp } from "../../../stores/appStore";
import type { PendingEditProposal } from "../../../stores/appStore";
(useApp as unknown as { getState: () => unknown }).getState = () => ({
  currentProject: () => CURRENT,
  currentProjectId: "p1",
  editTimelineId: EDIT.timelineId,
  editClipId: EDIT.clipId,
  editClipIds: EDIT.clipIds,
  editTrackId: EDIT.trackId,
  editFrame: EDIT.frame,
  pendingEdit: EDIT.pending,
  editBatchDraft: EDIT.batchDraft,
  editGraphSel: EDIT.graphSel,
  previewProxyProfile: null,
  jobs: {},
  setEditFrame: EDIT_ACTIONS.setEditFrame,
  setPreviewProxyProfile: () => undefined,
  ...EDIT_ACTIONS,
});

const TL = {
  id: "t1", project_id: "p1", name: "Cut 1", description: "",
  fps_num: 24, fps_den: 1, status: "active", revision: 3,
  created_at: "t", updated_at: "t",
};
const V1 = {
  id: "v1", project_id: "p1", timeline_id: "t1", kind: "video",
  name: "V1", position: 0, visible: true, locked: false, muted: false,
  created_at: "t",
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
      keys: [
        { id: "k0", frame: 0, value: 0, interp: "linear" },
        { id: "k1", frame: 24, value: 24, interp: "linear" },
      ] },
    { id: "ch-op", param: "opacity", time_domain: "clip_local",
      enabled: false, static_value: 0.75, origin_tl_frames: 0,
      keys: [] },
  ] },
};

const TL2 = { ...TL, id: "t2", name: "Cut 2", revision: 1 };

function detail() {
  return { ...TL, tracks: [V1], clips: [CLIP], crossfades: [],
           total_duration_s: 2, undo_label: "Set animation keyframe",
           redo_label: null };
}

function detail2() {
  return { ...TL2, tracks: [], clips: [], crossfades: [],
           total_duration_s: 0, undo_label: null, redo_label: null };
}

function route(url: string) {
  if (url.endsWith("/timelines")) return Promise.resolve([TL]);
  if (url.includes("/timelines/t1")) return Promise.resolve(detail());
  return Promise.resolve(null);
}

describe("AnimationPage", () => {
  beforeEach(() => {
    cleanup(); vi.clearAllMocks(); CURRENT = PROJECT;
    EDIT.timelineId = null; EDIT.clipId = null; EDIT.frame = 0;
    EDIT.clipIds = []; EDIT.trackId = null;
    EDIT.pending = null; EDIT.batchDraft = null;
    apiFetch.mockImplementation(route);
    commitCommand.mockResolvedValue({ revision: 8 });
    previewCommand.mockResolvedValue({
      summary: "Add animation keyframe",
      resolved_anim: { operations: [{
        op: "anim.set", clip_id: "c1", action: "create_key",
        param: "pos_x", key_id: null, provisional_key: true,
        resolved_frame: 24, resolved_frame_domain: "clip_local",
      }], clips: ["c1"] },
      affected: [], warnings: [],
    });
  });

  it("lists timelines and renders the authoritative channel lanes", async () => {
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    // all eight params get a lane; channels render from clip.animation
    for (const p of ["pos_x", "scale_x", "rotation_deg", "opacity",
                     "anchor_x", "pos_y", "scale_y", "anchor_y"]) {
      expect(await screen.findByTestId(`lane-${p}`)).toBeTruthy();
    }
    expect(screen.getByTestId("anim-eval")).toBeTruthy();
    expect(screen.getByTestId("clip-animator")).toBeTruthy();
  });

  it("add-key previews the staged op then commits pinned", async () => {
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    const row = await screen.findByTestId("tinsp-pos_x");
    fireEvent.click(await waitFor(() =>
      row.querySelector("button[title*='insert a pos_x keyframe']")!));
    await screen.findByTestId("anim-pending");
    // proposal shows the planner's resolved effect verbatim
    expect(previewCommand).toHaveBeenCalledWith(
      "p1", "timeline.anim.set", expect.objectContaining({
        timeline_id: "t1", clip_id: "c1", param: "pos_x",
        frame: 0, interp: "linear",
        expected_timeline: { id: "t1", revision: 3 } }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "timeline.anim.set", expect.objectContaining({
        clip_id: "c1",
        expected_timeline: { id: "t1", revision: 3 } }), "timeline"));
    expect(EDIT.clipId).toBe("c1"); // shared context kept
  });

  it("keyframe inspector moves a key via anim.move with the pin", async () => {
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    const lane = await screen.findByTestId("glane-pos_x");
    // press the second key marker (k1 @ clip-local 24) — a zero-delta
    // pointer gesture selects it for the numeric inspector
    const keys = await waitFor(() =>
      lane.querySelectorAll("button[aria-label*='k1']"));
    fireEvent.pointerDown(keys[0], { clientX: 100 });
    fireEvent.pointerUp(keys[0], { clientX: 100 });
    const insp = await screen.findByTestId("key-inspector");
    fireEvent.change(insp.querySelector("input[aria-label='Keyframe frame']")!,
      { target: { value: "30" } });
    fireEvent.change(insp.querySelector("input[aria-label='Keyframe value']")!,
      { target: { value: "9" } });
    fireEvent.click(screen.getByRole("button", { name: "Move / update" }));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "timeline.anim.move", expect.objectContaining({
        timeline_id: "t1", clip_id: "c1", channel_id: "ch-pos",
        key_id: "k1", frame: 30, frame_domain: "clip_local",
        value: 9 }), "timeline"));
  });

  it("channel enable toggles through anim.enable", async () => {
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    const lane = await screen.findByTestId("lane-opacity");
    fireEvent.click(lane.querySelector(
      "input[aria-label='Enable opacity channel']")!);
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "timeline.anim.enable", expect.objectContaining({
        clip_id: "c1", channel_id: "ch-op", enabled: true,
        expected_timeline: { id: "t1", revision: 3 } }), "timeline"));
  });

  it("undo rides the pinned command path", async () => {
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByTestId("anim-undo"));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "timeline.undo", {
        timeline_id: "t1",
        expected_timeline: { id: "t1", revision: 3 } }, "timeline"));
  });

  it("stale preview errors surface the refresh affordance", async () => {
    previewCommand.mockRejectedValue(new Error(
      "422: timeline changed since preview — re-preview"));
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    const row = await screen.findByTestId("tinsp-pos_x");
    fireEvent.click(await waitFor(() =>
      row.querySelector("button[title*='insert a pos_x keyframe']")!));
    await screen.findByRole("alert");
    expect(screen.getByRole("button", { name: "Refresh timeline" }))
      .toBeTruthy();
  });

  it("a staged proposal is parked on timeline switch and restored on return", async () => {
    apiFetch.mockImplementation((url: string) => {
      if (url.endsWith("/timelines")) return Promise.resolve([TL, TL2]);
      if (url.includes("/timelines/t2")) return Promise.resolve(detail2());
      if (url.includes("/timelines/t1")) return Promise.resolve(detail());
      return Promise.resolve(null);
    });
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    const row = await screen.findByTestId("tinsp-pos_x");
    fireEvent.click(await waitFor(() =>
      row.querySelector("button[title*='insert a pos_x keyframe']")!));
    await screen.findByTestId("anim-pending");
    // switching timelines parks the proposal: the envelope stays in
    // the store while the panel leaves the view
    fireEvent.click(screen.getByRole("button", { name: /Cut 2/ }));
    await waitFor(() =>
      expect(screen.queryByTestId("anim-pending")).toBeNull());
    expect(EDIT.pending?.timelineId).toBe("t1");
    // returning restores the same pinned proposal — no re-preview
    previewCommand.mockClear();
    fireEvent.click(screen.getByRole("button", { name: /Cut 1/ }));
    const panel = await screen.findByTestId("anim-pending");
    expect(panel.textContent).toMatch(/Add animation keyframe/);
    expect(previewCommand).not.toHaveBeenCalled();
  });

  it("the batch queue refuses ops past the 128-op atomic bound", async () => {
    EDIT.batchDraft = { timelineId: "t1",
      ops: Array.from({ length: 128 }, (_, i) => ({ op: `o${i}` })) };
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByTestId("batch-toggle"));
    // the parked draft restores onto its timeline
    const panel = await screen.findByTestId("batch-panel");
    expect(panel.textContent).toMatch(/128\/128/);
    // one more staged op cannot grow the queue past the bound
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    const row = await screen.findByTestId("tinsp-pos_x");
    fireEvent.click(await waitFor(() =>
      row.querySelector("button[title*='insert a pos_x keyframe']")!));
    await screen.findByRole("alert");
    expect(screen.getByRole("alert").textContent).toMatch(/at most 128/);
    expect(EDIT.batchDraft?.ops.length).toBe(128);
  });

  it("ctrl-click builds a compatible multi-selection and publishes it", async () => {
    apiFetch.mockImplementation((url: string) => {
      if (url.endsWith("/timelines")) return Promise.resolve([TL]);
      if (url.includes("/timelines/t1")) {
        return Promise.resolve(
          { ...detail(), clips: [CLIP, { ...CLIP, id: "c2" }] });
      }
      return Promise.resolve(null);
    });
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    await screen.findByTestId("clip-animator");
    expect(EDIT.trackId).toBe("v1"); // owning track follows the clip
    fireEvent.click(screen.getByRole("button", { name: /c2/ }),
      { ctrlKey: true });
    expect(EDIT.clipIds).toEqual(["c1", "c2"]);
    expect(EDIT.clipId).toBe("c2"); // focused clip = last clicked
  });

  it("a late timeline response cannot overwrite the switched context", async () => {
    let releaseT1: (d: unknown) => void = () => {};
    apiFetch.mockImplementation((url: string) => {
      if (url.endsWith("/timelines")) return Promise.resolve([TL, TL2]);
      if (url.includes("/timelines/t2")) return Promise.resolve(detail2());
      if (url.includes("/timelines/t1")) {
        return new Promise((res) => { releaseT1 = res; });
      }
      return Promise.resolve(null);
    });
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    // t1's detail request is still in flight; the user switches to t2
    fireEvent.click(screen.getByRole("button", { name: /Cut 2/ }));
    await screen.findByRole("heading", { name: "Cut 2" });
    // t1's response lands late — the superseded request is dropped
    await act(async () => { releaseT1(detail()); });
    expect(screen.getByRole("heading", { name: "Cut 2" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /c1/ })).toBeNull();
  });

  // ── AVEP-2-I2 — professional curve graph through the governed
  //    page: same shared selection/playhead/proposal pipeline, never
  //    a parallel commit path.
  it("the curve graph shares selection, playhead and governed staging",
    async () => {
      render(createElement(AnimationPage));
      fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
      fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
      const graph = await screen.findByTestId("anim-curve-graph");
      expect(graph).toBeTruthy();
      expect(screen.getByTestId("graph-lane-px")).toBeTruthy();
      // canonical curve geometry rendered for the channel
      expect(screen.getByTestId("graph-curve-pos_x")).toBeTruthy();
      // a zero-delta gesture on a graph key selects it — the shared
      // selection feeds BOTH the lane inspector and the graph panel
      const k = screen.getByTestId("gkey-k1");
      fireEvent.pointerDown(k, { clientX: 400, clientY: 20 });
      fireEvent.pointerUp(k, { clientX: 400, clientY: 20 });
      await screen.findByTestId("key-inspector");
      await screen.findByTestId("graph-key-panel");
      // the assistant-facing presentation selection was published
      await waitFor(() => expect(EDIT.graphSel).toMatchObject({
        timelineId: "t1", clipId: "c1", channelId: "ch-pos",
        keyId: "k1", param: "pos_x", count: 1,
        keys: [{ channelId: "ch-pos", keyId: "k1", param: "pos_x" }] }));
      // a 2D drag stages ONE governed move proposal — nothing commits
      const startY = 20;
      fireEvent.pointerDown(k, { clientX: 400, clientY: startY });
      fireEvent.pointerMove(k, { clientX: 441, clientY: startY + 40 });
      fireEvent.pointerUp(k, { clientX: 441, clientY: startY + 40 });
      await screen.findByTestId("anim-pending");
      await waitFor(() => expect(previewCommand).toHaveBeenCalledWith(
        "p1", "timeline.anim.move", expect.objectContaining({
          clip_id: "c1", channel_id: "ch-pos", key_id: "k1",
          frame: 27, frame_domain: "channel" })));
      expect(commitCommand).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: "Apply" }));
      await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
        "p1", 7, "timeline.anim.move", expect.objectContaining({
          key_id: "k1" }), "timeline"));
    });

  it("graph double-click insertion previews anim.set on the lane " +
     "channel", async () => {
      render(createElement(AnimationPage));
      fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
      fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
      await screen.findByTestId("anim-curve-graph");
      // ppf = 800/58 with the jsdom fallback width; 166px → frame ~10
      fireEvent.doubleClick(screen.getByTestId("graph-lane-px"),
        { clientX: 166, clientY: 75 });
      await screen.findByTestId("anim-pending");
      await waitFor(() => expect(previewCommand).toHaveBeenCalledWith(
        "p1", "timeline.anim.set", expect.objectContaining({
          clip_id: "c1", param: "pos_x", frame: 10,
          frame_domain: "clip_local" })));
    });

  it("a graph marquee + multi-key drag stages one atomic anim.batch",
    async () => {
      render(createElement(AnimationPage));
      fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
      fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
      await screen.findByTestId("anim-curve-graph");
      const l = screen.getByTestId("graph-lane-px");
      // marquee the whole lane → both keys selected
      fireEvent.pointerDown(l, { clientX: 5, clientY: 148 });
      fireEvent.pointerMove(l, { clientX: 790, clientY: 2 });
      fireEvent.pointerUp(l);
      // drag the focused key +2 frames → both selected keys move
      const k = screen.getByTestId("gkey-k0");
      fireEvent.pointerDown(k, { clientX: 300, clientY: 100 });
      fireEvent.pointerMove(k, { clientX: 328, clientY: 100 });
      fireEvent.pointerUp(k, { clientX: 328, clientY: 100 });
      await screen.findByTestId("anim-pending");
      await waitFor(() => expect(previewCommand).toHaveBeenCalledWith(
        "p1", "timeline.anim.batch", expect.objectContaining({
          timeline_id: "t1",
          operations: [
            expect.objectContaining({
              op: "anim.move", clip_id: "c1", key_id: "k0", frame: 2 }),
            expect.objectContaining({
              op: "anim.move", clip_id: "c1", key_id: "k1", frame: 26 }),
          ] })));
      expect(commitCommand).not.toHaveBeenCalled();
    });

  /* I2-QM (R04) — governed lifecycle focus: cancel-unchanged,
   * stale reject, duplicate-apply impossibility, pinned ownership,
   * redo, atomic rollback retention. */

  const stageAddKey = async () => {
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    const row = await screen.findByTestId("tinsp-pos_x");
    fireEvent.click(await waitFor(() =>
      row.querySelector("button[title*='insert a pos_x keyframe']")!));
    await screen.findByTestId("anim-pending");
  };

  it("discarding a staged proposal changes nothing — no commit, " +
     "no phantom state", async () => {
    await stageAddKey();
    expect(previewCommand).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    await waitFor(() =>
      expect(screen.queryByTestId("anim-pending")).toBeNull());
    expect(commitCommand).not.toHaveBeenCalled();
    expect(EDIT.pending).toBeNull();
    // the lane keeps showing committed state — no optimistic residue
    expect(screen.getByTestId("anim-curve-graph")).toBeTruthy();
  });

  it("a stale-rejected commit keeps the proposal pinned for " +
     "re-preview — never silently retried", async () => {
    commitCommand.mockRejectedValue(new Error(
      "422: expected revision 3 but timeline is at revision 4 — stale"));
    await stageAddKey();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await screen.findByRole("alert");
    // the refusal surfaced the refresh affordance AND kept the
    // pinned envelope — an apply must never half-commit
    expect(screen.getByRole("button", { name: "Refresh timeline" }))
      .toBeTruthy();
    expect(screen.getByTestId("anim-pending")).toBeTruthy();
    expect(EDIT.pending?.timelineId).toBe("t1");
  });

  it("one approval = one commit — a duplicate apply is impossible", async () => {
    await stageAddKey();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() =>
      expect(screen.queryByTestId("anim-pending")).toBeNull());
    expect(commitCommand).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Apply" })).toBeNull();
    expect(EDIT.pending).toBeNull();
  });

  it("a proposal pinned to another timeline never applies here", async () => {
    EDIT.pending = {
      workspace: "animation",
      ops: [{ op: "anim.set", clip_id: "c9", param: "pos_x",
              frame: 0, frame_domain: "clip_local", value: 1 }],
      proposal: { summary: "Other timeline", warnings: [],
                  resolved_anim: { operations: [] } },
      timelineId: "t2", timelineRevision: 9 };
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: /c1/ }));
    await screen.findByTestId("anim-curve-graph");
    // t2's parked envelope stays parked — no panel, no apply surface
    expect(screen.queryByTestId("anim-pending")).toBeNull();
    expect(EDIT.pending?.timelineId).toBe("t2");
    expect(commitCommand).not.toHaveBeenCalled();
  });

  it("redo rides the same pinned command path as undo", async () => {
    apiFetch.mockImplementation((url: string) => {
      if (url.endsWith("/timelines")) return Promise.resolve([TL]);
      if (url.includes("/timelines/t1"))
        return Promise.resolve({ ...detail(),
          redo_label: "Move animation keyframe" });
      return Promise.resolve(null);
    });
    render(createElement(AnimationPage));
    fireEvent.click(await screen.findByRole("button", { name: /Cut 1/ }));
    fireEvent.click(await screen.findByTestId("anim-redo"));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "timeline.redo", {
        timeline_id: "t1",
        expected_timeline: { id: "t1", revision: 3 } }, "timeline"));
  });

  it("a failed batch commit retains the whole pinned proposal — " +
     "atomic, never partially applied", async () => {
    commitCommand.mockRejectedValue(new Error("batch rejected"));
    await stageAddKey();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await screen.findByRole("alert");
    // nothing was cleared: the envelope still holds every pinned op
    expect(EDIT.pending?.ops).toHaveLength(1);
    expect(screen.getByTestId("anim-pending").textContent)
      .toMatch(/Add animation keyframe/);
  });
});
