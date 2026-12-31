// AVEP-1-I5 — persistent contextual assistant: shared editing context,
// deterministic recipe → preview → pinned approval → commit, supported
// prompt overrides, honest unsupported-intent handling, stale/stale-op
// invalidation and per-timeline isolation.
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup, fireEvent, render, screen, waitFor,
} from "@testing-library/react";
import { createElement } from "react";
import { AssistantPanel } from "./AssistantPanel";

const apiFetch = vi.fn();
const commitCommand = vi.fn();
const previewCommand = vi.fn();

const listCamerasMock = vi.fn(() => Promise.resolve([]));

vi.mock("../../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
  listCameras: () => listCamerasMock(),
  /* AVEP-3-I4 — the follow library (empty: no follow rows staged). */
  listCameraFollows: () => Promise.resolve([]),
  /* AVEP-4-I1 — the track library + source probe (empty / stubbed:
   * no tracking rows staged in these tests). */
  listTracks: () => Promise.resolve([]),
  listAssetVersions: () => Promise.resolve([]),
  /* AVEP-4-I2 — the clip mask stack (empty: no mask rows staged). */
  listClipMasks: (_p: string, cid: string) => Promise.resolve(
    { clip_id: cid, masks: [],
      stack: { contract: "maskstack/v1", masks: [] } }),
  /* AVEP-4-I3 — the tracking-camera binding library (empty: no
   * binding rows staged in these tests). */
  listTrackingCameras: () => Promise.resolve([]),
}));
vi.mock("../../../api/commands", () => ({
  commitCommand: (...a: unknown[]) => commitCommand(...a),
  previewCommand: (...a: unknown[]) => previewCommand(...a),
}));

// A REAL zustand store inside the mocked module — the assistant's
// session continuity depends on store subscriptions firing, so a
// function-shaped useApp stub cannot exercise the lifecycle honestly.
vi.mock("../../../stores/appStore", async () => {
  const { create } = await import("zustand");
  const store = create<Record<string, unknown>>()(() => ({}));
  return {
    useApp: store,
    EMPTY_ASSISTANT_SESSION: {
      recipeId: null, prompt: "", overrides: {},
      stagedOpsJson: null, graphRequest: null, presetRequest: null,
      note: null },
  };
});
import { useApp } from "../../../stores/appStore";
const store = useApp as unknown as {
  setState: (p: Record<string, unknown> |
    ((s: Record<string, unknown>) => Record<string, unknown>)) => void;
  getState: () => Record<string, unknown>;
};

const PROJECT = { id: "p1", revision: 7, name: "Demo", status: "active" };

const seed = (over: Record<string, unknown> = {}) => {
  store.setState({
    currentProject: () => PROJECT,
    refreshProjectData: () => Promise.resolve(),
    currentProjectId: "p1",
    workspaceTab: "animation",
    editTimelineId: "t1", editClipId: "c1", editClipIds: ["c1"],
    editTrackId: "v1", editFrame: 0,
    pendingEdit: null, assistantOpen: true, assistantSessions: {},
    editGraphSel: null,
    setEditGraphSel: (v: unknown) =>
      store.setState({ editGraphSel: v }),
    setAssistantOpen: (v: boolean) =>
      store.setState({ assistantOpen: v }),
    setAssistantSession: (tl: string, s: unknown) =>
      store.setState((st: Record<string, unknown>) => {
        const sessions = {
          ...(st.assistantSessions as Record<string, unknown>) };
        if (s === null) delete sessions[tl]; else sessions[tl] = s;
        return { assistantSessions: sessions };
      }),
    setPendingEdit: (p: unknown) =>
      store.setState({ pendingEdit: p }),
    ...over,
  });
};

const pendingEdit = () =>
  store.getState().pendingEdit as {
    workspace: string; ops: Record<string, unknown>[];
    timelineId: string; timelineRevision: number;
  } | null;
const sessions = () =>
  store.getState().assistantSessions as Record<string, {
    recipeId: string | null; stagedOpsJson: string | null;
    overrides: Record<string, unknown>;
    graphRequest: { label: string;
      ops: Record<string, unknown>[];
      target: { channelId: string; keyId: string; param: string };
      count: number } | null }>;

const CHAN = {
  id: "ch-op", param: "opacity", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: [] as { id: string; frame: number; value: number;
                interp: string }[],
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
  created_at: "t", animation: { version: 1, channels: [CHAN] },
};
const TL = {
  id: "t1", project_id: "p1", name: "Cut 1", description: "",
  fps_num: 24, fps_den: 1, status: "active", revision: 3,
  created_at: "t", updated_at: "t",
};

const detail = (rev = 3) => ({ ...TL, revision: rev, tracks: [{
  id: "v1", project_id: "p1", timeline_id: "t1", kind: "video",
  name: "V1", position: 0, visible: true, locked: false, muted: false,
  created_at: "t" }], clips: [CLIP], crossfades: [], total_duration_s: 2,
  undo_label: null, redo_label: null });

function route(url: string) {
  if (url.includes("/timelines/t1")) return Promise.resolve(detail());
  return Promise.resolve(null);
}

const mount = () => render(createElement(AssistantPanel));

const PREVIEW = {
  summary: "Set animation keyframes",
  resolved_anim: { operations: [
    { op: "anim.set", clip_id: "c1", action: "create_key",
      param: "opacity", provisional_key: true, resolved_frame: 0,
      resolved_frame_domain: "clip_local" },
    { op: "anim.set", clip_id: "c1", action: "create_key",
      param: "opacity", provisional_key: true, resolved_frame: 24,
      resolved_frame_domain: "clip_local" },
  ], clips: ["c1"] },
  affected: [], warnings: [] };

describe("AssistantPanel — presence and context", () => {
  beforeEach(() => {
    cleanup(); vi.clearAllMocks(); seed();
    apiFetch.mockImplementation(route);
    commitCommand.mockResolvedValue({ revision: 4 });
    previewCommand.mockResolvedValue(PREVIEW);
  });

  it("is collapsible — a labeled rail button when closed", async () => {
    store.setState({ assistantOpen: false });
    mount();
    fireEvent.click(screen.getByTestId("assistant-collapsed"));
    expect(store.getState().assistantOpen).toBe(true);
  });

  it("shows the shared editing context once loaded", async () => {
    mount();
    const ctx = await screen.findByTestId("assistant-context");
    await waitFor(() => expect(ctx.textContent).toMatch(/Cut 1/));
    expect(ctx.textContent).toMatch(/r3/);
    expect(ctx.textContent).toMatch(/24\.00 fps/);
    expect(ctx.textContent).toMatch(/clip-local 0f of 48f/);
    expect(ctx.textContent).toMatch(/1 animation channel/);
    expect(ctx.textContent).toMatch(/Viewing: Animation/);
  });

  it("declares its honest local scope", async () => {
    mount();
    await screen.findByTestId("assistant-context");
    const panel = screen.getByTestId("assistant-panel");
    expect(panel.textContent).toMatch(/local · rule-based/);
    expect(panel.textContent).toMatch(/cannot render previews/);
    expect(panel.textContent).toMatch(/never an approval/);
  });

  it("asks for a clip when none is selected", async () => {
    seed({ editClipId: null, editClipIds: [] });
    mount();
    const ctx = await screen.findByTestId("assistant-context");
    await waitFor(() => expect(ctx.textContent).toMatch(/pick a clip/));
    expect(screen.queryByTestId("assistant-recipes")).toBeNull();
  });
});

describe("AssistantPanel — governed proposal lifecycle", () => {
  beforeEach(() => {
    cleanup(); vi.clearAllMocks(); seed();
    apiFetch.mockImplementation(route);
    commitCommand.mockResolvedValue({ revision: 4 });
    previewCommand.mockResolvedValue(PREVIEW);
  });

  it("a recipe → plan → one anim.batch preview → shared pending", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Fade in" }));
    const plan = await screen.findByTestId("assistant-plan");
    expect(plan.textContent).toMatch(/Keyframes at clip-local frames 0 → 24/);
    expect(plan.textContent).toMatch(/opacity 0% → 100%/);
    fireEvent.click(screen.getByTestId("assistant-preview"));
    await waitFor(() => expect(previewCommand).toHaveBeenCalledWith(
      "p1", "timeline.anim.batch", expect.objectContaining({
        timeline_id: "t1",
        operations: expect.arrayContaining([expect.objectContaining({
          op: "anim.set", param: "opacity", frame: 0, value: 0,
          frame_domain: "clip_local" })]),
        expected_timeline: { id: "t1", revision: 3 } })));
    // the shared envelope carries workspace attribution + the pin
    expect(pendingEdit()?.workspace).toBe("assistant");
    expect(pendingEdit()?.timelineRevision).toBe(3);
    expect(sessions().t1.stagedOpsJson).toBeTruthy();
  });

  it("Apply commits the pinned proposal then refreshes", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Fade in" }));
    fireEvent.click(await screen.findByTestId("assistant-preview"));
    await screen.findByTestId("assistant-pending");
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "timeline.anim.batch", expect.objectContaining({
        expected_timeline: { id: "t1", revision: 3 } }), "timeline"));
    await waitFor(() => expect(pendingEdit()).toBeNull());
    // authoritative refresh was issued after commit
    expect(apiFetch.mock.calls.filter(
      (c) => String(c[0]).includes("/timelines/t1")).length)
      .toBeGreaterThanOrEqual(2);
  });

  it("a stale pinned proposal needs a fresh preview before approval", async () => {
    // the timeline advanced to r4 since this proposal was pinned at r3
    apiFetch.mockImplementation((url: string) =>
      url.includes("/timelines/t1")
        ? Promise.resolve(detail(4)) : Promise.resolve(null));
    seed({ pendingEdit: {
      workspace: "assistant",
      ops: [{ op: "anim.set", clip_id: "c1", param: "opacity",
              frame: 0, frame_domain: "clip_local", value: 0,
              interp: "ease_in_out" }],
      proposal: { summary: "Set animation keyframes", warnings: [],
                  resolved_anim: { operations: [] } },
      timelineId: "t1", timelineRevision: 3 } });
    mount();
    const pending = await screen.findByTestId("assistant-pending");
    expect(pending.textContent).toMatch(/changed since this preview/);
    expect(screen.queryByRole("button", { name: "Apply" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Preview again" }));
    await waitFor(() => expect(previewCommand).toHaveBeenCalledWith(
      "p1", "timeline.anim.set", expect.objectContaining({
        expected_timeline: { id: "t1", revision: 4 } })));
    // the re-preview re-pins to the live revision — a duplicate commit
    // of the stale envelope is impossible
    await waitFor(() =>
      expect(pendingEdit()?.timelineRevision).toBe(4));
  });

  it("changing the recipe after staging discards the stale approval", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Fade in" }));
    fireEvent.click(await screen.findByTestId("assistant-preview"));
    await screen.findByTestId("assistant-pending");
    fireEvent.click(screen.getByRole("button", { name: "Fade out" }));
    expect(pendingEdit()).toBeNull();
    const note = await screen.findByTestId("assistant-note");
    expect(note.textContent).toMatch(/request changed/);
  });

  it("a proposal staged in another workspace shows its origin", async () => {
    seed({ pendingEdit: {
      workspace: "animation",
      ops: [{ op: "anim.set", clip_id: "c1", param: "pos_x", frame: 4,
              frame_domain: "clip_local", value: 8, interp: "linear" }],
      proposal: { summary: "Add animation keyframe", warnings: [],
                  resolved_anim: { operations: [] } },
      timelineId: "t1", timelineRevision: 3 } });
    mount();
    const pending = await screen.findByTestId("assistant-pending");
    expect(pending.textContent).toMatch(/Staged in Animation/);
    expect(pending.textContent).toMatch(/same pinned preview/);
  });
});

describe("AssistantPanel — prompt overrides + honesty", () => {
  beforeEach(() => {
    cleanup(); vi.clearAllMocks(); seed();
    apiFetch.mockImplementation(route);
    previewCommand.mockResolvedValue({ summary: "s",
      resolved_anim: { operations: [] }, affected: [], warnings: [] });
  });

  const prompt = (text: string) => {
    fireEvent.change(screen.getByLabelText("Assistant prompt"),
      { target: { value: text } });
    fireEvent.click(screen.getByRole("button", { name: "Interpret" }));
  };

  it("a supported prompt selects the recipe and parses overrides", async () => {
    mount();
    await screen.findByTestId("assistant-recipes");
    prompt("fade in over 3 seconds");
    const parsed = await screen.findByTestId("assistant-parse");
    expect(parsed.textContent).toMatch(/recipe: fade in/);
    expect(parsed.textContent).toMatch(/72f/);
    expect(sessions().t1.recipeId).toBe("fade_in");
    expect(sessions().t1.overrides.durationFrames).toBe(72);
    // the plan now reflects the override, clamped to the clip
    const plan = await screen.findByTestId("assistant-plan");
    await waitFor(() =>
      expect(plan.textContent).toMatch(/frames 0 → 47/));
  });

  it("an unsupported instruction is refused honestly — never staged", async () => {
    mount();
    await screen.findByTestId("assistant-recipes");
    prompt("make it bounce");
    const parsed = await screen.findByTestId("assistant-parse");
    expect(parsed.textContent).toMatch(/didn't understand.*bounce/);
    expect(parsed.textContent).toMatch(/supported wording/);
    expect(previewCommand).not.toHaveBeenCalled();
    expect(pendingEdit()).toBeNull();
  });

  it("a conflicting prompt reports the conflict without acting", async () => {
    mount();
    await screen.findByTestId("assistant-recipes");
    prompt("fade in over 2 seconds and 10 frames");
    const parsed = await screen.findByTestId("assistant-parse");
    expect(parsed.textContent).toMatch(/two durations/);
    expect(previewCommand).not.toHaveBeenCalled();
  });
});

/* I2-QM (R03) — substantive graph-context integration: the published
 * curve-graph selection resolves to canonical identities, the bounded
 * applicable actions plan governed ops pinned at interpret time, and
 * everything rides the same shared preview→approval→commit bridge. */
describe("AssistantPanel — graph-context assist", () => {
  const GCHAN = {
    id: "ch-x", param: "pos_x", time_domain: "clip_local",
    enabled: true, static_value: null, origin_tl_frames: 0,
    keys: [
      { id: "k1", frame: 0, value: 0, interp: "bezier",
        curve: { out: { mode: "unified" } } },
      { id: "k2", frame: 12, value: 10, interp: "bezier",
        curve: { in: { mode: "unified" }, out: { mode: "unified" } } },
      { id: "k3", frame: 24, value: 20, interp: "hold" },
    ] };
  const GCLIP = { ...CLIP,
    animation: { version: 1, channels: [GCHAN] } };
  const gdetail = (rev = 3) => ({ ...detail(rev), clips: [GCLIP] });
  const groute = (url: string) => url.includes("/timelines/t1")
    ? Promise.resolve(gdetail()) : Promise.resolve(null);
  const gsel = (keyId = "k2", count = 1) => ({
    timelineId: "t1", clipId: "c1", channelId: "ch-x",
    keyId, param: "pos_x", count,
    keys: [{ channelId: "ch-x", keyId, param: "pos_x" }] });

  beforeEach(() => {
    cleanup(); vi.clearAllMocks();
    seed({ editGraphSel: gsel() });
    apiFetch.mockImplementation(groute);
    commitCommand.mockResolvedValue({ revision: 4 });
    previewCommand.mockResolvedValue(PREVIEW);
  });

  it("resolves the real selected key — identity, state, actions", async () => {
    mount();
    const graph = await screen.findByTestId("assistant-graph");
    expect(graph.textContent).toMatch(/pos_x/);
    expect(graph.textContent).toMatch(/key k2/);
    expect(graph.textContent).toMatch(/frame 12/);
    expect(graph.textContent).toMatch(/clip_local domain/);
    expect(graph.textContent).toMatch(/bezier/);
    expect(graph.textContent).toMatch(/unified/);
    const actions = screen.getByTestId("assistant-graph-actions");
    for (const label of ["Smooth tangents", "Ease out of key",
        "Ease into key", "Break tangents", "Reset tangents",
        "Convert for export", "Delete this key"]) {
      expect(actions.textContent).toContain(label);
    }
  });

  it("an action pins resolved canonical ops — preview rides the bridge", async () => {
    mount();
    const actions = await screen.findByTestId("assistant-graph-actions");
    fireEvent.click(screen.getByRole("button", { name: "Ease out of key" }));
    await waitFor(() => {
      const req = sessions().t1?.graphRequest;
      expect(req?.ops).toEqual([{ op: "anim.curve", clip_id: "c1",
        key_id: "k2", easing: "ease_out" }]);
      expect(req?.target).toEqual(
        { channelId: "ch-x", keyId: "k2", param: "pos_x" });
    });
    const plan = screen.getByTestId("assistant-graph-plan");
    expect(plan.textContent).toMatch(/Ease out of key/);
    expect(plan.textContent).toMatch(/key k2/);
    fireEvent.click(screen.getByTestId("assistant-graph-preview"));
    await waitFor(() => expect(previewCommand).toHaveBeenCalledWith(
      "p1", "timeline.anim.curve", expect.objectContaining({
        timeline_id: "t1", clip_id: "c1", key_id: "k2",
        easing: "ease_out",
        expected_timeline: { id: "t1", revision: 3 } })));
    expect(pendingEdit()?.workspace).toBe("assistant");
    expect(pendingEdit()?.timelineRevision).toBe(3);
    void actions;
  });

  it("a graph prompt routes to the bounded grammar — never a recipe", async () => {
    mount();
    await screen.findByTestId("assistant-recipes");
    fireEvent.change(screen.getByLabelText("Assistant prompt"),
      { target: { value: "ease out of the selected key" } });
    fireEvent.click(screen.getByRole("button", { name: "Interpret" }));
    await waitFor(() => {
      expect(sessions().t1?.graphRequest?.ops).toEqual(
        [{ op: "anim.curve", clip_id: "c1", key_id: "k2",
           easing: "ease_out" }]);
    });
    expect(sessions().t1.recipeId).toBeNull();
    expect(screen.getByTestId("assistant-graph-plan").textContent)
      .toMatch(/Ease out of key/);
  });

  it("refuses inapplicable + unsupported graph requests honestly", async () => {
    seed({ editGraphSel: gsel("k1") });   // first key — no in-segment
    mount();
    await screen.findByTestId("assistant-graph");
    fireEvent.change(screen.getByLabelText("Assistant prompt"),
      { target: { value: "ease into the selected key" } });
    fireEvent.click(screen.getByRole("button", { name: "Interpret" }));
    const parsed = await screen.findByTestId("assistant-parse");
    expect(parsed.textContent).toMatch(/no incoming bezier/);
    expect(sessions().t1?.graphRequest ?? null).toBeNull();
    expect(previewCommand).not.toHaveBeenCalled();
  });

  it("a moved selection cannot redirect pinned ops — divergence shown", async () => {
    mount();
    await screen.findByTestId("assistant-graph-actions");
    fireEvent.click(screen.getByRole("button", { name: "Break tangents" }));
    await waitFor(() => expect(sessions().t1?.graphRequest?.target.keyId)
      .toBe("k2"));
    store.setState({ editGraphSel: gsel("k1") });
    const div = await screen.findByTestId("assistant-graph-diverged");
    expect(div.textContent).toMatch(/pinned to key k2/);
    // the pinned request still targets k2 — never silently retargeted
    expect(sessions().t1.graphRequest?.ops[0]?.key_id).toBe("k2");
  });

  it("a stale selection is disclosed — no phantom actions", async () => {
    seed({ editGraphSel: gsel("gone") });
    mount();
    const graph = await screen.findByTestId("assistant-graph");
    expect(graph.textContent).toMatch(/no longer matches/);
    expect(screen.queryByTestId("assistant-graph-actions")).toBeNull();
  });

  it("a key under the shared proposal is marked staged, not applied", async () => {
    seed({ editGraphSel: gsel(), pendingEdit: {
      workspace: "animation",
      ops: [{ op: "anim.set", clip_id: "c1", key_id: "k2", value: 5 }],
      proposal: { summary: "Set animation keyframes", warnings: [],
                  resolved_anim: { operations: [] } },
      timelineId: "t1", timelineRevision: 3 } });
    mount();
    await screen.findByTestId("assistant-graph");
    const note = await screen.findByTestId("assistant-graph-pending");
    expect(note.textContent).toMatch(/staged under the pending/);
    // committed value is still what the context reports — the staged
    // projection is never mistaken for applied state
    expect(screen.getByTestId("assistant-graph").textContent)
      .toMatch(/key k2/);
  });
});

/* AVEP-2-I4 — contextual preset assist: library-aware
 * recommendations ranked on the real clip, a bounded preset grammar
 * for prompt overrides, and pinned preset_apply ops that ride the
 * same preview → approval → commit envelope as every proposal. */
describe("AssistantPanel — preset assist", () => {
  const PUSH_IN = {
    id: "builtin.cinematic-push-in", revision: 1, schema_version: 1,
    scope: "builtin", name: "Cinematic Push In", category: "cinematic",
    description: "Camera-like settle-in.", favorite: false,
    provenance: { source: "builtin" },
    template: {
      duration: { frames: 32, fps_num: 24, fps_den: 1 },
      channels: [
        { param: "scale_x", keys: [
          { dt: 0, value_param: "from_scale", interp: "ease_in_out" },
          { dt: 32, value: 1, interp: "ease_in_out" }] },
        { param: "scale_y", keys: [
          { dt: 0, value_param: "from_scale", interp: "ease_in_out" },
          { dt: 32, value: 1, interp: "ease_in_out" }] },
        { param: "opacity", keys: [
          { dt: 0, value: 0, interp: "ease_in_out" },
          { dt: 32, value: 1, interp: "ease_in_out" }] }],
      params: [{ name: "from_scale", type: "number", default: 0.8,
                 minimum: 0.05, maximum: 4 }],
      compatibility: { export_compatible: true } } };
  const PLIB = { items: [PUSH_IN], total: 1, categories: ["cinematic"] };
  const proute = (url: string) =>
    url.includes("/anim-presets") ? Promise.resolve(PLIB)
      : route(url);

  beforeEach(() => {
    cleanup(); vi.clearAllMocks(); seed();
    apiFetch.mockImplementation(proute);
    commitCommand.mockResolvedValue({ revision: 4 });
    previewCommand.mockResolvedValue(PREVIEW);
  });

  it("recommends presets against the real clip — click pins a request", async () => {
    mount();
    const recs = await screen.findByTestId("assistant-presets");
    expect(recs.textContent).toMatch(/Cinematic Push In/);
    fireEvent.click(screen.getByRole("button",
      { name: /Cinematic Push In/ }));
    await waitFor(() => {
      const req = sessions().t1?.presetRequest;
      expect(req?.presetId).toBe("builtin.cinematic-push-in");
      expect(req?.count).toBe(1);
      expect(req?.ops[0]).toMatchObject({
        op: "anim.preset_apply", clip_id: "c1",
        preset_id: "builtin.cinematic-push-in",
        preset_revision: 1 });
    });
    fireEvent.click(screen.getByTestId("assistant-preset-preview"));
    await waitFor(() => expect(previewCommand).toHaveBeenCalledWith(
      "p1", "timeline.anim.preset_apply", expect.objectContaining({
        preset_id: "builtin.cinematic-push-in", at_frame: 0,
        duration: 32, preset_revision: 1,
        expected_timeline: { id: "t1", revision: 3 } })));
    expect(pendingEdit()?.workspace).toBe("assistant");
  });

  it("explicit 'camera' wording beats preset vocabulary — routes to " +
     "the camera grammar (regression for preset-steals-camera)",
  async () => {
    listCamerasMock.mockResolvedValue(
      [{ id: "cam-a", name: "Hero" }] as never);
    mount();
    await screen.findByTestId("assistant-presets");
    fireEvent.change(screen.getByLabelText("Assistant prompt"),
      { target: { value: "push in on the camera" } });
    fireEvent.click(screen.getByRole("button", { name: "Interpret" }));
    await waitFor(() => {
      const req = sessions().t1?.cameraRequest;
      expect(req?.stepCommands).toContain("camera.create");
    });
    expect(sessions().t1?.presetRequest ?? null).toBeNull();
  });

  it("a preset prompt parses overrides and pins the governed op", async () => {
    mount();
    await screen.findByTestId("assistant-recipes");
    fireEvent.change(screen.getByLabelText("Assistant prompt"),
      { target: { value: "use a cinematic push-in over two seconds," +
          " increase scale by 15%, and preserve existing rotation" } });
    fireEvent.click(screen.getByRole("button", { name: "Interpret" }));
    await waitFor(() => {
      const op = sessions().t1?.presetRequest?.ops[0];
      expect(op).toMatchObject({
        preset_id: "builtin.cinematic-push-in", duration: 48,
        params: { from_scale: 0.92 },
        exclude_params: ["rotation_deg"] });
    });
    const parsed = screen.getByTestId("assistant-parse");
    expect(parsed.textContent).toMatch(/Cinematic Push In/);
    fireEvent.click(screen.getByTestId("assistant-preset-preview"));
    await screen.findByTestId("assistant-pending");
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "timeline.anim.preset_apply",
      expect.objectContaining({
        preset_id: "builtin.cinematic-push-in", duration: 48,
        expected_timeline: { id: "t1", revision: 3 } }), "timeline"));
    await waitFor(() => expect(pendingEdit()).toBeNull());
  });

  it("an unmatchable preset request is refused honestly — never staged", async () => {
    mount();
    await screen.findByTestId("assistant-recipes");
    fireEvent.change(screen.getByLabelText("Assistant prompt"),
      { target: { value: "use the wobble preset" } });
    fireEvent.click(screen.getByRole("button", { name: "Interpret" }));
    const parsed = await screen.findByTestId("assistant-parse");
    expect(parsed.textContent).toMatch(/no preset matched/);
    expect(sessions().t1?.presetRequest ?? null).toBeNull();
    expect(previewCommand).not.toHaveBeenCalled();
    expect(pendingEdit()).toBeNull();
  });
});

describe("AssistantPanel — isolation", () => {
  beforeEach(() => {
    cleanup(); vi.clearAllMocks(); seed();
    apiFetch.mockImplementation(route);
  });

  it("sessions are keyed by timeline — another timeline's recipe never leaks", async () => {
    seed({ assistantSessions: {
      t2: { recipeId: "zoom_in", prompt: "x", overrides: {},
            stagedOpsJson: null, note: null } } });
    mount();
    await screen.findByTestId("assistant-recipes");
    // t1 is selected — t2's zoom_in must NOT appear pressed
    expect(sessions().t1).toBeUndefined();
    const zoom = screen.getByRole("button", { name: "Gentle zoom in" });
    expect(zoom.getAttribute("aria-pressed")).toBe("false");
    const fade = screen.getByRole("button", { name: "Fade in" });
    expect(fade.getAttribute("aria-pressed")).toBe("false");
  });
});

describe("AssistantPanel — spatial plan lifecycle (I2-QM R03)", () => {
  beforeEach(() => {
    cleanup(); vi.clearAllMocks(); seed();
    apiFetch.mockImplementation(route);
  });

  const SPATIAL_REQ = (over: Record<string, unknown> = {}) => ({
    label: "create path → bind clip → set ops",
    geometry: { version: 1, closed: false, nodes: [], segments: [] },
    ops: [{ op: "spatial.mode", clip_id: "c1", mode: "parametric" }],
    stepLabels: ["create path", "bind clip", "set ops"],
    stepIndex: 0, createdPathId: null, clipId: "c1",
    ...over });

  const seedSpatial = (req = SPATIAL_REQ()) => seed({
    assistantSessions: { t1: {
      recipeId: null, prompt: "", overrides: {}, stagedOpsJson: null,
      graphRequest: null, presetRequest: null, note: null,
      spatialRequest: req } } });

  const spatialSession = () =>
    (sessions().t1 ?? {}) as {
      spatialRequest: { stepIndex: number } | null;
      note: string | null };

  it("a plan pinned to another clip is disclosed stale — never " +
    "silently retargeted", async () => {
    seedSpatial(SPATIAL_REQ({ clipId: "c-other" }));
    mount();
    expect(await screen.findByTestId("assistant-spatial-stale"))
      .toBeTruthy();
    expect(screen.queryByTestId("assistant-spatial-step-preview-btn"))
      .toBeNull();
    expect(screen.queryByTestId("assistant-spatial-step-apply"))
      .toBeNull();
    expect(previewCommand).not.toHaveBeenCalled();
    cleanup();
  });

  it("cancel discards a fresh plan — nothing committed", async () => {
    seedSpatial();
    mount();
    fireEvent.click(
      await screen.findByTestId("assistant-spatial-cancel"));
    await waitFor(() =>
      expect(spatialSession().spatialRequest).toBeNull());
    expect(spatialSession().note).toMatch(/nothing was committed/);
    cleanup();
  });

  it("cancel after committed steps discloses the partial state", async () => {
    seedSpatial(SPATIAL_REQ({ stepIndex: 1, createdPathId: "path-9" }));
    mount();
    // the partial-progress chip is always visible mid-plan
    expect(await screen.findByTestId("assistant-spatial-partial"))
      .toBeTruthy();
    fireEvent.click(screen.getByTestId("assistant-spatial-cancel"));
    await waitFor(() => {
      const s = spatialSession();
      expect(s.spatialRequest).toBeNull();
      expect(s.note).toMatch(/1 of 3 steps were already committed/);
      expect(s.note).toMatch(/path-9/);
      expect(s.note).toMatch(/no automatic rollback/);
    });
    cleanup();
  });

  it("the pinned clip's plan previews step 1 only when that clip " +
    "is selected", async () => {
    seedSpatial();
    mount();
    const btn =
      await screen.findByTestId("assistant-spatial-step-preview-btn");
    expect(btn.textContent).toMatch(/Preview step 1/);
    cleanup();
  });
});
