// AVEP-2-I4 — preset library controls: bounded fetch + filters,
// favorites, the guided/professional apply dialog (parameter
// overrides, exclusion, placement, revision pin) staging through the
// shared governed path, capture of selected canonical channels,
// revision-pinned management, and Escape/cancel cleanup.
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup, fireEvent, render, screen, waitFor,
} from "@testing-library/react";
import { createElement } from "react";
import { PresetLibrary } from "./PresetLibrary";

const apiFetch = vi.fn();
const commitCommand = vi.fn();

vi.mock("../../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
}));
vi.mock("../../../api/commands", () => ({
  commitCommand: (...a: unknown[]) => commitCommand(...a),
  previewCommand: vi.fn(),
}));
vi.mock("../../../stores/appStore", async () => {
  const { create } = await import("zustand");
  const store = create<Record<string, unknown>>()(() => ({}));
  return { useApp: store };
});
import { useApp } from "../../../stores/appStore";
const store = useApp as unknown as {
  setState: (p: Record<string, unknown>) => void;
};

const CH = (param: string, keys: { dt: number; value?: number;
            value_param?: string }[]) =>
  ({ param, keys: keys.map((k) => ({ interp: "ease_in_out", ...k })) });

const PUSH_IN = {
  id: "builtin.cinematic-push-in", revision: 1, schema_version: 1,
  scope: "builtin", name: "Cinematic Push In", category: "cinematic",
  description: "Camera-like settle-in.", favorite: false,
  provenance: { source: "builtin" },
  template: {
    duration: { frames: 32, fps_num: 24, fps_den: 1 },
    channels: [
      CH("scale_x", [{ dt: 0, value_param: "from_scale" },
                     { dt: 32, value: 1 }]),
      CH("scale_y", [{ dt: 0, value_param: "from_scale" },
                     { dt: 32, value: 1 }]),
      CH("opacity", [{ dt: 0, value: 0 }, { dt: 32, value: 1 }])],
    params: [{ name: "from_scale", type: "number", default: 0.8,
               minimum: 0.05, maximum: 4 }],
    compatibility: { export_compatible: true } },
};
const USER_P = {
  id: "up.door", revision: 4, schema_version: 1, scope: "project",
  name: "Door Swing", category: "custom", description: "Captured.",
  favorite: false, provenance: { source: "capture" },
  template: {
    duration: { frames: 20, fps_num: 24, fps_den: 1 },
    channels: [CH("rotation_deg", [{ dt: 0, value: -30 },
                                   { dt: 20, value: 0 }])],
    params: [], compatibility: { export_compatible: true } },
};
const LIB = { items: [PUSH_IN, USER_P], total: 2,
              categories: ["cinematic", "custom"] };

const CLIP = {
  id: "c1", start_frames: 0, in_frame: 0, out_frame: 96,
  src_fps_num: 24, src_fps_den: 1,
  animation: { version: 1, channels: [
    { id: "ch-o", param: "opacity", time_domain: "clip_local",
      enabled: true, static_value: null, origin_tl_frames: 0,
      keys: [{ id: "k0", frame: 0, value: 0, interp: "linear" },
             { id: "k1", frame: 24, value: 1, interp: "linear" }] },
  ] },
} as never;

function route(url: string) {
  if (url.includes("/anim-presets")) return Promise.resolve(LIB);
  return Promise.resolve(null);
}

const PROJECT = { id: "p1", revision: 7 };
const seed = () => store.setState({
  currentProject: () => PROJECT,
});

function mount(stage = vi.fn()) {
  render(createElement(PresetLibrary, {
    clip: CLIP, clipLocal: 12, busy: false, stage }));
  return stage;
}

async function openLib() {
  fireEvent.click(await screen.findByTestId("preset-library-open"));
  await waitFor(() =>
    expect(apiFetch).toHaveBeenCalledWith(
      expect.stringContaining("/anim-presets?")));
}

beforeEach(() => {
  cleanup(); apiFetch.mockReset(); commitCommand.mockReset();
  apiFetch.mockImplementation(route);
  commitCommand.mockResolvedValue({ ok: true });
  seed();
});

describe("PresetLibrary — browse, search, filters", () => {
  it("opens the bounded library and lists presets with metadata", async () => {
    mount();
    await openLib();
    expect(await screen.findByText("Cinematic Push In")).toBeTruthy();
    expect(screen.getByText("Door Swing")).toBeTruthy();
    expect(apiFetch.mock.calls[0][0]).toContain("limit=100");
    fireEvent.click(
      await screen.findByLabelText("Apply Cinematic Push In"));
    const sch = screen.getByTestId("preset-schematic");
    expect(sch.getAttribute("aria-label")).toContain("not rendered");
  });

  it("sends search/category/scope/favorite filters to the endpoint", async () => {
    mount();
    await openLib();
    fireEvent.change(screen.getByLabelText("Search presets"),
      { target: { value: "push" } });
    fireEvent.keyDown(screen.getByLabelText("Search presets"),
      { key: "Enter" });
    await waitFor(() => expect(apiFetch.mock.calls.some(
      (c) => String(c[0]).includes("q=push"))).toBe(true));
    fireEvent.change(screen.getByLabelText("Filter by scope"),
      { target: { value: "project" } });
    fireEvent.click(screen.getByLabelText("Apply filters"));
    await waitFor(() => expect(apiFetch.mock.calls.some(
      (c) => String(c[0]).includes("scope=project"))).toBe(true));
    fireEvent.click(screen.getByLabelText("Favorites only"));
    fireEvent.click(screen.getByLabelText("Apply filters"));
    await waitFor(() => expect(apiFetch.mock.calls.some(
      (c) => String(c[0]).includes("favorite=true"))).toBe(true));
  });

  it("favorites a built-in via the governed command — no revision", async () => {
    mount(); await openLib();
    fireEvent.click(
      await screen.findByLabelText("Favorite Cinematic Push In"));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "anim.preset.favorite",
      { preset_id: "builtin.cinematic-push-in", favorite: true },
      "ui"));
  });
});

describe("PresetLibrary — apply dialog", () => {
  it("stages a pinned preset_apply op with guided defaults", async () => {
    const stage = mount(); await openLib();
    fireEvent.click(
      await screen.findByLabelText("Apply Cinematic Push In"));
    fireEvent.click(await screen.findByLabelText(
      "Stage Cinematic Push In for preview"));
    expect(stage).toHaveBeenCalledTimes(1);
    const op = stage.mock.calls[0][0][0];
    expect(op).toMatchObject({
      op: "anim.preset_apply", clip_id: "c1",
      preset_id: "builtin.cinematic-push-in",
      at_frame: 12, duration: 32, intensity: 1,
      direction: "forward", preset_revision: 1 });
    expect(op.params).toBeUndefined();       // defaults — no overrides
  });

  it("professional overrides flow into the staged op", async () => {
    const stage = mount(); await openLib();
    fireEvent.click(
      await screen.findByLabelText("Apply Cinematic Push In"));
    fireEvent.change(screen.getByLabelText(/Placement frame/),
      { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText(/Duration in frames/),
      { target: { value: "40" } });
    fireEvent.change(screen.getByLabelText(/Intensity/),
      { target: { value: "1.5" } });
    fireEvent.change(screen.getByLabelText("Direction"),
      { target: { value: "reverse" } });
    fireEvent.change(screen.getByLabelText(/Parameter from_scale/),
      { target: { value: "0.9" } });
    fireEvent.click(
      screen.getByLabelText(/Exclude opacity/));
    fireEvent.click(screen.getByLabelText(/nearest-frame/));
    fireEvent.click(screen.getByLabelText(/Displace colliding/));
    fireEvent.click(screen.getByLabelText(
      "Stage Cinematic Push In for preview"));
    const op = stage.mock.calls[0][0][0];
    expect(op).toMatchObject({
      at_frame: 5, duration: 40, intensity: 1.5,
      direction: "reverse", rounding: "round", replace: true,
      params: { from_scale: 0.9 }, exclude_params: ["opacity"] });
  });

  it("refuses invalid inputs locally — nothing stages", async () => {
    const stage = mount(); await openLib();
    fireEvent.click(
      await screen.findByLabelText("Apply Cinematic Push In"));
    fireEvent.change(screen.getByLabelText(/Duration in frames/),
      { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText(/Parameter from_scale/),
      { target: { value: "9" } });
    fireEvent.click(screen.getByLabelText(
      "Stage Cinematic Push In for preview"));
    expect(stage).not.toHaveBeenCalled();
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toMatch(/positive integer frame/);
    expect(alert.textContent).toMatch(/above its maximum 4/);
  });

  it("Escape cancels — cleanup, nothing staged", async () => {
    const stage = mount(); await openLib();
    fireEvent.click(
      await screen.findByLabelText("Apply Cinematic Push In"));
    expect(screen.getByTestId("preset-apply-dialog")).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() =>
      expect(screen.queryByTestId("preset-apply-dialog")).toBeNull());
    expect(stage).not.toHaveBeenCalled();
  });
});

describe("PresetLibrary — capture + manage", () => {
  it("captures explicitly selected channels as a governed create", async () => {
    mount(); await openLib();
    fireEvent.click(await screen.findByLabelText(
      /Capture this clip's animation/));
    fireEvent.change(screen.getByLabelText("Preset name"),
      { target: { value: "Door Swing" } });
    fireEvent.click(screen.getByLabelText("Save the captured preset"));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "anim.preset.create",
      expect.objectContaining({
        name: "Door Swing", scope: "project",
        capture: { clip_id: "c1", channel_ids: ["ch-o"] } }),
      "ui"));
  });

  it("built-ins offer duplicate only — never edit/delete", async () => {
    mount(); await openLib();
    fireEvent.click(
      await screen.findByLabelText("Manage Cinematic Push In"));
    expect(screen.getByLabelText(/Duplicate/)).toBeTruthy();
    expect(screen.queryByLabelText("Save preset metadata")).toBeNull();
    expect(screen.queryByLabelText(/Delete Cinematic/)).toBeNull();
    fireEvent.click(screen.getByLabelText(/Duplicate/));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "anim.preset.duplicate",
      { preset_id: "builtin.cinematic-push-in" }, "ui"));
  });

  it("user presets update/delete revision-pinned, delete confirms", async () => {
    mount(); await openLib();
    fireEvent.click(await screen.findByLabelText("Manage Door Swing"));
    fireEvent.change(screen.getByLabelText("Rename preset"),
      { target: { value: "Swing v2" } });
    fireEvent.click(screen.getByLabelText("Save preset metadata"));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "anim.preset.update",
      { preset_id: "up.door", revision: 4,
        name: "Swing v2", category: "custom" }, "ui"));
    fireEvent.click(await screen.findByLabelText("Delete Door Swing"));
    fireEvent.click(
      await screen.findByLabelText("Confirm delete Door Swing"));
    await waitFor(() => expect(commitCommand).toHaveBeenCalledWith(
      "p1", 7, "anim.preset.delete",
      { preset_id: "up.door", revision: 4 }, "ui"));
  });
});
