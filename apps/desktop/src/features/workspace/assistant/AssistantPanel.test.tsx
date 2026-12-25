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

vi.mock("../../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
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
      stagedOpsJson: null, note: null },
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
    overrides: Record<string, unknown> }>;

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
