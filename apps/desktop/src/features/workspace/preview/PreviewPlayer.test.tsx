// AVEP-P1-I12 — the shared player surface: transport controls, honest
// state/fidelity badges, committed-revision binding, the acceptance
// hook, and disposal. happy-dom — frame sources and the 2d context
// are controlled fakes; decode evidence is the CDP script's job.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { PreviewPlayer } from "./PreviewPlayer";
import type {
  Asset, TimelineClip, TimelineDetail, TimelineTrack,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";

const apiFetch = vi.fn();
vi.mock("../../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
  fetchAssetObjectUrl: () => Promise.resolve("blob:fake"),
  fetchAssetBytes: () => Promise.resolve(new ArrayBuffer(8)),
}));

vi.mock("./frameSource", async (importOriginal) => {
  const m = await importOriginal<typeof import("./frameSource")>();
  class FakeVideo {
    constructor(
      readonly projectId: string, readonly assetId: string,
      readonly fpsNum: number, readonly fpsDen: number) {}
    prepare() { return Promise.resolve(); }
    async frameAt() {
      return { ok: true, verified: true,
        drawable: { draw: {} as CanvasImageSource, w: 640, h: 360 } };
    }
    current() { return { draw: {} as CanvasImageSource, w: 640, h: 360 }; }
    element() { return null; }
    dispose() { /* */ }
  }
  return { ...m, VideoFrameSource: FakeVideo,
    rvfcSupported: () => true };
});

const TRACK = (id: string, over: Partial<TimelineTrack> = {}): TimelineTrack => ({
  id, project_id: "p", timeline_id: "t", kind: "video",
  name: id.toUpperCase(), position: 0,
  visible: true, locked: false, muted: false,
  gain_db: 0, solo: false,
  automation_json: "[]", automation_interp: "linear",
  created_at: "2026-01-01", ...over,
});
const CLIP = (id: string, over: Partial<TimelineClip> = {}): TimelineClip => ({
  id, project_id: "p", timeline_id: "t", track_id: "v1",
  start_frames: 0, position: 0,
  source_asset_id: "a", source_version_id: "v",
  source_sha256: "ab".repeat(32),
  in_frame: 0, out_frame: 72,
  src_frames: 72, src_fps_num: 24, src_fps_den: 1,
  src_duration_s: 3, src_has_audio: true, gain_db: 0,
  fade_in_units: 0, fade_in_curve: "linear",
  fade_out_units: 0, fade_out_curve: "linear",
  automation_json: "[]",
  shot_id: null, scene_id: null,
  created_at: "2026-01-01", ...over,
});
const DETAIL = (over: Partial<TimelineDetail> = {}): TimelineDetail => ({
  id: "t", project_id: "p", name: "Cut", description: "",
  fps_num: 24, fps_den: 1, status: "active", revision: 3,
  created_at: "2026-01-01", updated_at: "2026-01-01",
  tracks: [TRACK("v1")],
  clips: [CLIP("c0")],
  crossfades: [],
  total_duration_s: 3,
  undo_label: null, redo_label: null,
  ...over,
});
const ASSET = (over: Partial<Asset> = {}): Asset => ({
  id: "a", project_id: "p", kind: "video",
  name: "clip.mp4", byte_size: 1_000_000, sha256: "ab".repeat(32),
  media_json: { probe: { ok: true, codec: "h264",
    width: 640, height: 360, fps: 24, frames: 72, vfr: false } },
  created_at: "2026-01-01", ...over,
} as Asset);

const getCtx = vi.fn();
const w = () => window as unknown as Record<string, unknown>;

beforeEach(() => {
  cleanup();
  apiFetch.mockReset();
  apiFetch.mockResolvedValue({ items: [ASSET()], total: 1 });
  getCtx.mockReset();
  getCtx.mockReturnValue({
    calls: [] as unknown[][],
    save() { /* */ }, restore() { /* */ },
    transform() { /* */ }, drawImage() { /* */ }, fillRect() { /* */ },
    globalAlpha: 1, fillStyle: "#000",
    canvas: { width: 640, height: 360 },
  });
  HTMLCanvasElement.prototype.getContext = getCtx as never;
  useApp.getState().setEditFrame(0);
});

describe("PreviewPlayer", () => {
  it("renders transport, timecode and the interactive fidelity label", async () => {
    render(createElement(PreviewPlayer,
      { detail: DETAIL(), projectId: "p" }));
    expect(screen.getByLabelText("Play preview")).toBeTruthy();
    expect(screen.getByLabelText("Previous frame")).toBeTruthy();
    expect(screen.getByLabelText("Next frame")).toBeTruthy();
    expect(screen.getByTestId("preview-tc")).toBeTruthy();
    await waitFor(() =>
      expect(screen.getByTestId("preview-state").textContent)
        .toBe("ready"));
    expect(screen.getByTestId("preview-fidelity").textContent)
      .toContain("interactive");
  });

  it("sizes the canvas to the composite surface", async () => {
    render(createElement(PreviewPlayer,
      { detail: DETAIL(), projectId: "p" }));
    await waitFor(() =>
      expect(screen.getByTestId("preview-state").textContent)
        .toBe("ready"));
    const cv = screen.getByTestId("preview-canvas") as HTMLCanvasElement;
    await waitFor(() => expect(cv.width).toBe(640));
    expect(cv.height).toBe(360);
  });

  it("refused clips surface diagnostics, not silence", async () => {
    apiFetch.mockResolvedValue({ items: [], total: 0 });
    render(createElement(PreviewPlayer,
      { detail: DETAIL(), projectId: "p" }));
    await waitFor(() =>
      expect(screen.getByTestId("preview-state").textContent)
        .toBe("degraded"));
    expect(screen.getByTestId("preview-diags")).toBeTruthy();
  });

  it("unqualified timeline rate → unavailable, play disabled", async () => {
    render(createElement(PreviewPlayer,
      { detail: DETAIL({ fps_num: 25 }), projectId: "p" }));
    await waitFor(() =>
      expect(screen.getByTestId("preview-state").textContent)
        .toBe("unavailable"));
    expect(screen.getByLabelText("Play preview"))
      .toHaveProperty("disabled", true);
  });

  it("installs the __p1Preview acceptance hook and removes it on unmount", async () => {
    const r = render(createElement(PreviewPlayer,
      { detail: DETAIL(), projectId: "p" }));
    const hook = w().__p1Preview as {
      coord: () => unknown; requestFrame: (n: number) => Promise<unknown>;
    } | undefined;
    expect(hook).toBeTruthy();
    await waitFor(() => expect(hook!.coord()).toBeTruthy());
    r.unmount();
    expect(w().__p1Preview).toBeUndefined();
  });

  it("idle with no canvas context — honest, not crashing", async () => {
    getCtx.mockReturnValue(null);
    render(createElement(PreviewPlayer,
      { detail: DETAIL(), projectId: "p" }));
    await waitFor(() =>
      expect(screen.getByTestId("preview-state").textContent)
        .toBe("idle"));
  });

  it("P-6 — preparation strategy control + hook surfaces", async () => {
    render(createElement(PreviewPlayer,
      { detail: DETAIL(), projectId: "p" }));
    await waitFor(() =>
      expect(screen.getByTestId("preview-state").textContent)
        .toBe("ready"));
    // Adaptive is the recommended default; all three strategies are
    // offered and pushed into the coordinator.
    const sel = screen.getByTestId(
      "prep-strategy") as HTMLSelectElement;
    expect(sel.value).toBe("adaptive");
    expect([...sel.options].map((o) => o.value))
      .toEqual(["adaptive", "fixed", "off"]);
    const hook = w().__p1Preview as {
      preparation?: () => { strategy: string; issued: number };
      setPrepStrategy?: (s: "adaptive" | "fixed" | "off") => void;
      cancelPreparation?: () => void;
    } | undefined;
    expect(hook?.preparation?.().strategy).toBe("adaptive");
    hook?.setPrepStrategy?.("fixed");
    expect(hook?.preparation?.().strategy).toBe("fixed");
    // With no issued preparation requests, cancellation is a no-op —
    // no governed cancel POST fires.
    apiFetch.mockClear();
    hook?.cancelPreparation?.();
    expect(apiFetch.mock.calls.filter((c) =>
      String(c[0]).includes("/cancel"))).toHaveLength(0);
    expect(screen.getByTestId("prep-status")).toBeTruthy();
  });
});
