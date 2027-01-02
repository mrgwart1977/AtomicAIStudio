// AVEP-4-I5 — the Compositing workspace: canonical layer list,
// inspector over composite.set/matte/reset + routed authorities
// (opacity → anim.batch, ordering → clip.move, visibility →
// track.update), inspection modes + solo, and the governed
// preview→apply proposal envelope with stale-pin honesty.
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup, fireEvent, render, screen, waitFor,
} from "@testing-library/react";
import { act, createElement } from "react";
import { CompositingPage } from "./CompositingPage";

const apiFetch = vi.fn();
const listClipMasks = vi.fn();
const commitCommand = vi.fn();
const previewCommand = vi.fn();

vi.mock("../../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
  listClipMasks: (...a: unknown[]) => listClipMasks(...a),
  listSpatialPaths: () => Promise.resolve([]),
  listCameras: () => Promise.resolve([]),
  listTracks: () => Promise.resolve([]),
  listAssetVersions: () => Promise.resolve([]),
  listProjectCommands: () => Promise.resolve([]),
}));
vi.mock("../../../api/commands", () => ({
  commitCommand: (...a: unknown[]) => commitCommand(...a),
  previewCommand: (...a: unknown[]) => previewCommand(...a),
}));
/* the player is its own tested unit — here it's a stub that records
 * the wiring props the page computes. */
const playerProps = vi.fn();
vi.mock("../preview/PreviewPlayer", () => ({
  PreviewPlayer: (p: {
    detail: unknown; projectId: string;
    inspect: { mode: string; clipId: string } | null;
    solo: ReadonlySet<string>;
  }) => {
    playerProps(p);
    return createElement("div", { "data-testid": "preview-stub" },
      `inspect:${p.inspect?.mode ?? "composite"}:${
        p.inspect?.clipId ?? ""}|solo:${[...p.solo].join(",")}`);
  },
}));

const PROJECT = { id: "p1", revision: 7, name: "Demo", status: "active" };
const EDIT = {
  timelineId: null as string | null,
  clipId: null as string | null,
  frame: 0,
  pendingComposite: null as Record<string, unknown> | null,
};
/* reactive mini-store — selector results are the page's subscribed
 * fields; every mutating action notifies subscribers so the page
 * re-renders exactly like the real zustand store. */
const listeners = new Set<() => void>();
const notify = () => { for (const l of [...listeners]) l(); };
const EDIT_ACTIONS = {
  selectEditTimeline: (id: string | null) => {
    if (EDIT.timelineId !== id) {
      EDIT.timelineId = id; EDIT.clipId = null; EDIT.frame = 0;
      notify();
    }
  },
  selectEditClip: (id: string | null) => {
    EDIT.clipId = id; notify();
  },
  setWorkspaceTab: vi.fn(),
  setPendingCompositeEdit: (p: Record<string, unknown> | null) => {
    EDIT.pendingComposite = p;
  },
};
const STORE = () => ({
  currentProject: () => PROJECT,
  refreshProjectData: () => Promise.resolve(),
  currentProjectId: "p1",
  editTimelineId: EDIT.timelineId,
  editClipId: EDIT.clipId,
  editFrame: EDIT.frame,
  pendingCompositeEdit: EDIT.pendingComposite,
  ...EDIT_ACTIONS,
});
vi.mock("../../../stores/appStore", () => ({
  useApp: (sel: (s: unknown) => unknown) =>
    // eslint-disable-next-line react-hooks/rules-of-hooks
    React.useSyncExternalStore(
      (l: () => void) => {
        listeners.add(l); return () => { listeners.delete(l); };
      },
      () => sel(STORE())),
}));
import { useApp } from "../../../stores/appStore";
import * as React from "react";
(useApp as unknown as { getState: () => unknown }).getState = STORE;

const TL = {
  id: "t1", project_id: "p1", name: "Cut 1", description: "",
  fps_num: 24, fps_den: 1, status: "active", revision: 3,
  created_at: "t", updated_at: "t",
};
const TRACK = (id: string, position: number, over = {}) => ({
  id, project_id: "p1", timeline_id: "t1", kind: "video",
  name: id.toUpperCase(), position, visible: true, locked: false,
  muted: false, created_at: "t", ...over,
});
const CLIP = (id: string, trackId: string, over = {}) => ({
  id, project_id: "p1", timeline_id: "t1", track_id: trackId,
  start_frames: 0, position: 0, source_asset_id: `asset-${id}`,
  source_version_id: "v1", source_sha256: "s", in_frame: 0,
  out_frame: 48, src_frames: 48, src_fps_num: 24, src_fps_den: 1,
  src_duration_s: 2, src_has_audio: true, gain_db: 0,
  fade_in_units: 0, fade_in_curve: "linear", fade_out_units: 0,
  fade_out_curve: "linear", automation_json: "[]",
  automation_interp: "linear", shot_id: null, scene_id: null,
  created_at: "t", ...over,
});
const LAYER = (over = {}) => ({
  version: 1, enabled: true, blend_mode: "normal", locked: false,
  matte: { mode: "none", source_clip_id: null }, ...over,
});

// v0 (position 0) is the BOTTOM lane; v1 (position 1) draws over it.
const DETAIL = () => ({
  ...TL, revision: 3,
  tracks: [TRACK("v0", 0), TRACK("v1", 1), TRACK("a0", 2,
    { kind: "audio" })],
  clips: [
    CLIP("c0", "v0"),
    CLIP("c1", "v1", { composite: { layer: LAYER() } }),
    CLIP("ac0", "a0"),
  ],
  crossfades: [], total_duration_s: 2,
  undo_label: null, redo_label: null,
});

function route(url: string) {
  if (url.endsWith("/timelines")) return Promise.resolve([TL]);
  if (url.includes("/timelines/t1")) return Promise.resolve(DETAIL());
  return Promise.resolve(null);
}

describe("CompositingPage", () => {
  beforeEach(() => {
    cleanup(); vi.clearAllMocks();
    EDIT.timelineId = null; EDIT.clipId = null; EDIT.frame = 0;
    EDIT.pendingComposite = null;
    apiFetch.mockImplementation(route);
    listClipMasks.mockResolvedValue({ clip_id: "c1", masks: [] });
    previewCommand.mockResolvedValue({
      summary: "Set composite layer",
      resolved_composite: { operations: [] },
      affected: [], warnings: [],
    });
    commitCommand.mockResolvedValue({ revision: 4 });
  });

  it("lists visual layers top-first; audio lanes never appear", async () => {
    render(createElement(CompositingPage));
    await waitFor(() =>
      expect(screen.getByTestId("comp-layer-c0")).toBeTruthy());
    const ul = screen.getByTestId("comp-layers");
    // v1 (position 1, top) sorts before v0; the audio clip is absent
    expect(screen.queryByTestId("comp-layer-ac0")).toBeNull();
    const kids = [...ul.querySelectorAll("[data-testid^=comp-layer-]")];
    expect(kids.map((k) => k.getAttribute("data-testid")))
      .toEqual(["comp-layer-c1", "comp-layer-c0"]);
  });

  it("selecting a layer renders the inspector with its committed "
     + "composite state", async () => {
    render(createElement(CompositingPage));
    fireEvent.click(await screen.findByTestId("comp-select-c1"));
    const insp = await screen.findByTestId("comp-inspector");
    expect(insp).toBeTruthy();
    expect((screen.getByTestId("comp-enabled") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByTestId("comp-blend") as HTMLSelectElement).value).toBe("normal");
    expect((screen.getByTestId("comp-matte-mode") as HTMLSelectElement).value).toBe("none");
  });

  it("a clip with no composite state shows the create-layer affordance",
     async () => {
      render(createElement(CompositingPage));
      fireEvent.click(await screen.findByTestId("comp-select-c0"));
      await screen.findByTestId("comp-create-layer");
      fireEvent.click(screen.getByTestId("comp-create-layer"));
      await waitFor(() => expect(previewCommand).toHaveBeenCalled());
      const [, cmd, payload] = previewCommand.mock.calls[0];
      expect(cmd).toBe("timeline.composite.set");
      expect(payload).toMatchObject({
        timeline_id: "t1", clip_id: "c0",
        expected_timeline: { id: "t1", revision: 3 },
      });
      // staged proposal renders; nothing committed yet
      await screen.findByTestId("comp-proposal");
      expect(commitCommand).not.toHaveBeenCalled();
    });

  it("blend changes stage composite.set through the governed "
     + "envelope", async () => {
    render(createElement(CompositingPage));
    fireEvent.click(await screen.findByTestId("comp-select-c1"));
    await screen.findByTestId("comp-inspector");
    fireEvent.change(screen.getByTestId("comp-blend"),
      { target: { value: "screen" } });
    await waitFor(() => expect(previewCommand).toHaveBeenCalled());
    const [, cmd, payload] = previewCommand.mock.calls[0];
    expect(cmd).toBe("timeline.composite.set");
    expect(payload).toMatchObject({
      clip_id: "c1", blend_mode: "screen",
      expected_timeline: { id: "t1", revision: 3 },
    });
  });

  it("matte mode stages composite.matte with the first valid "
     + "source candidate", async () => {
    render(createElement(CompositingPage));
    fireEvent.click(await screen.findByTestId("comp-select-c1"));
    await screen.findByTestId("comp-inspector");
    fireEvent.change(screen.getByTestId("comp-matte-mode"),
      { target: { value: "alpha" } });
    await waitFor(() => expect(previewCommand).toHaveBeenCalled());
    const [, cmd, payload] = previewCommand.mock.calls[0];
    expect(cmd).toBe("timeline.composite.matte");
    expect(payload.mode).toBe("alpha");
    // c0 is the only valid source (audio lane excluded, self excluded)
    expect(payload.source_clip_id).toBe("c0");
  });

  it("opacity routes to the transform channel via anim.batch — "
     + "never a composite field", async () => {
    render(createElement(CompositingPage));
    fireEvent.click(await screen.findByTestId("comp-select-c1"));
    await screen.findByTestId("comp-inspector");
    fireEvent.change(screen.getByTestId("comp-opacity"),
      { target: { value: "50" } });
    await waitFor(() => expect(previewCommand).toHaveBeenCalled());
    const [, cmd, payload] = previewCommand.mock.calls[0];
    expect(cmd).toBe("timeline.anim.batch");
    const ops = payload.operations as Record<string, unknown>[];
    expect(ops[0].op).toBe("transform.set");
    expect(JSON.stringify(ops)).toContain("opacity");
  });

  it("ordering + visibility + lock ride their own authorities in "
     + "expert mode", async () => {
    render(createElement(CompositingPage));
    fireEvent.click(await screen.findByTestId("comp-select-c1"));
    await screen.findByTestId("comp-inspector");
    fireEvent.click(screen.getByTestId("comp-expert"));
    // c1 is on the TOP visual lane — it can only go down
    expect((screen.getByTestId("comp-order-up") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByTestId("comp-order-down"));
    await waitFor(() => expect(previewCommand).toHaveBeenCalled());
    let [, cmd, payload] = previewCommand.mock.calls.at(-1)!;
    expect(cmd).toBe("timeline.clip.move");
    expect(payload.to_track_id).toBe("v0");

    fireEvent.click(screen.getByTestId("comp-eye-c0"));
    await waitFor(() => expect(previewCommand.mock.calls.length)
      .toBe(2));
    [, cmd, payload] = previewCommand.mock.calls.at(-1)!;
    expect(cmd).toBe("timeline.track.update");
    expect(payload).toMatchObject({ track_id: "v0", visible: false });

    fireEvent.click(screen.getByTestId("comp-locked"));
    await waitFor(() => expect(previewCommand.mock.calls.length)
      .toBe(3));
    [, cmd, payload] = previewCommand.mock.calls.at(-1)!;
    expect(cmd).toBe("timeline.composite.set");
    expect(payload.locked).toBe(true);
  });

  it("a locked layer disables the mutation controls", async () => {
    apiFetch.mockImplementation((url: string) => {
      if (url.endsWith("/timelines")) return Promise.resolve([TL]);
      const d = DETAIL();
      d.clips[1] = CLIP("c1", "v1",
        { composite: { layer: LAYER({ locked: true }) } });
      return Promise.resolve(d);
    });
    render(createElement(CompositingPage));
    fireEvent.click(await screen.findByTestId("comp-select-c1"));
    await screen.findByTestId("comp-inspector");
    expect((screen.getByTestId("comp-blend") as HTMLSelectElement).disabled).toBe(true);
    expect((screen.getByTestId("comp-enabled") as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByTestId("comp-expert"));
    expect((screen.getByTestId("comp-reset") as HTMLButtonElement).disabled).toBe(true);
  });

  it("inspection modes wire {mode, clipId} into the player; solo is "
     + "inspection-only", async () => {
    render(createElement(CompositingPage));
    fireEvent.click(await screen.findByTestId("comp-select-c1"));
    await screen.findByTestId("comp-inspector");
    const stub = screen.getByTestId("preview-stub");
    expect(stub.textContent).toContain("inspect:composite:");
    fireEvent.click(screen.getByTestId("comp-inspect-alpha"));
    expect(stub.textContent).toContain("inspect:alpha:c1");
    fireEvent.click(screen.getByTestId("comp-solo-c0"));
    expect(stub.textContent).toContain("solo:c0");
    // solo never stages a governed command
    expect(previewCommand).not.toHaveBeenCalled();
  });

  it("apply commits the staged proposal; cancel drops it", async () => {
    render(createElement(CompositingPage));
    fireEvent.click(await screen.findByTestId("comp-select-c1"));
    await screen.findByTestId("comp-inspector");
    fireEvent.change(screen.getByTestId("comp-blend"),
      { target: { value: "multiply" } });
    await screen.findByTestId("comp-proposal");
    fireEvent.click(screen.getByTestId("comp-proposal-apply"));
    await waitFor(() => expect(commitCommand).toHaveBeenCalled());
    const [pid, rev, cmd, payload] = commitCommand.mock.calls[0];
    expect(pid).toBe("p1"); expect(rev).toBe(7);
    expect(cmd).toBe("timeline.composite.set");
    expect(payload.blend_mode).toBe("multiply");

    // re-stage then cancel — nothing commits
    commitCommand.mockClear(); previewCommand.mockClear();
    fireEvent.change(screen.getByTestId("comp-blend"),
      { target: { value: "screen" } });
    await screen.findByTestId("comp-proposal");
    fireEvent.click(screen.getByTestId("comp-proposal-cancel"));
    await waitFor(() =>
      expect(screen.queryByTestId("comp-proposal")).toBeNull());
    expect(commitCommand).not.toHaveBeenCalled();
  });

  it("a stale pinned revision disables apply and says so", async () => {
    render(createElement(CompositingPage));
    fireEvent.click(await screen.findByTestId("comp-select-c1"));
    await screen.findByTestId("comp-inspector");
    fireEvent.change(screen.getByTestId("comp-blend"),
      { target: { value: "darken" } });
    await screen.findByTestId("comp-proposal");
    // the timeline moved on under the staged proposal
    apiFetch.mockImplementation((url: string) => {
      if (url.endsWith("/timelines")) return Promise.resolve([TL]);
      const d = DETAIL(); d.revision = 4; return Promise.resolve(d);
    });
    // force a refresh: clearing the timeline select re-runs refresh,
    // which auto-reselects the first timeline and refetches detail
    fireEvent.change(screen.getByTestId("comp-timeline"),
      { target: { value: "" } });
    await waitFor(() =>
      expect(screen.getByTestId("comp-proposal").textContent)
        .toContain("timeline changed"));
    expect((screen.getByTestId("comp-proposal-apply") as HTMLButtonElement).disabled).toBe(true);
  });
});
