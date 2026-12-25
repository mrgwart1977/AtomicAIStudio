// AVEP-1-I5 — transform inspector: all eight params, units, linked
// scale (one atomic transform.set), zero-scale rejection, parameter
// reset, key insertion, interp and the five value states.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { TransformInspector, validateEntry } from "./TransformInspector";

const TL = {
  id: "t1", fps_num: 24, fps_den: 1, tracks: [], crossfades: [],
} as unknown as TimelineDetail;

const chan = (over: Partial<AnimChannelRow> = {}): AnimChannelRow => ({
  id: "ch1", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: [] as never, ...over,
} as AnimChannelRow);

const CLIP = {
  id: "c1", timeline_id: "t1", start_frames: 0, in_frame: 0,
  src_frames: 48, src_fps_num: 24, src_fps_den: 1,
  animation: { version: 1, channels: [
    chan({ static_value: 12, param: "pos_x" }),
    chan({ id: "ch-op", param: "opacity", static_value: 0.75 }),
    chan({ id: "ch-sc", param: "scale_x", enabled: false,
      static_value: 2 }),
    chan({ id: "ch-an", param: "rotation_deg", keys: [
      { id: "k0", frame: 0, value: 0, interp: "linear" },
    ] as never }),
  ] },
} as unknown as TimelineClip;

const EVAL = { values: {
  pos_x: 12, pos_y: 0, scale_x: 2, scale_y: 1, rotation_deg: 3,
  anchor_x: 0.5, anchor_y: 0.5, opacity: 0.75,
}, unresolved: [] as string[] };

let edits: { op: Record<string, unknown>; opts?: { stage?: boolean } }[];
function mount(proposedOps: Array<Record<string, unknown>> = []) {
  edits = [];
  return render(createElement(TransformInspector, {
    clip: CLIP, detail: TL, clipLocal: 10, extent: 48,
    evaluated: EVAL, proposedOps, busy: false,
    edit: (op, opts) => { edits.push({ op, opts }); return Promise.resolve(); },
  }));
}

const row = (p: string) => screen.getByTestId(`tinsp-${p}`);
const input = (p: string) =>
  row(p).querySelector("input[type='number']")! as HTMLInputElement;

describe("TransformInspector — structure and units", () => {
  beforeEach(() => cleanup());

  it("covers all eight canonical parameters with units", () => {
    mount();
    const labels: [string, string][] = [
      ["pos_x", "px"], ["pos_y", "px"], ["scale_x", "×"],
      ["scale_y", "×"], ["rotation_deg", "°"], ["anchor_x", "0–1"],
      ["anchor_y", "0–1"], ["opacity", "%"]];
    for (const [p, unit] of labels) {
      const r = row(p);
      expect(r).toBeTruthy();
      expect(r.textContent).toContain(unit);
    }
    // opacity is displayed as % — 0.75 → 75
    expect(input("opacity").value).toBe("75");
    // honest state chips (text, not color alone)
    expect(screen.getByTestId("tinsp-state-pos_x").textContent).toBe("static");
    expect(screen.getByTestId("tinsp-state-scale_x").textContent).toBe("disabled");
    expect(screen.getByTestId("tinsp-state-rotation_deg").textContent).toBe("animated");
    expect(screen.getByTestId("tinsp-state-pos_y").textContent).toBe("static");
  });

  it("flags proposed params from the pending ops", () => {
    mount([{ op: "anim.set", clip_id: "c1", param: "opacity" }]);
    expect(screen.getByTestId("tinsp-state-opacity").textContent)
      .toBe("proposed");
    expect(screen.getByTestId("tinsp-state-pos_y").textContent)
      .toBe("static");
  });

  it("shows evaluated values at the playhead + the labeled schematic", () => {
    mount();
    expect(row("rotation_deg").textContent).toContain("= 3°");
    const schem = screen.getByTestId("transform-schematic");
    expect(schem.textContent).toMatch(/not rendered video/i);
    expect(schem.textContent).toMatch(/Rotation 3°/);
  });
});

describe("TransformInspector — entry, validation, linked scale", () => {
  beforeEach(() => cleanup());

  it("Enter commits transform.set; opacity converts % → fraction", () => {
    mount();
    fireEvent.change(input("opacity"), { target: { value: "40" } });
    fireEvent.keyDown(input("opacity"), { key: "Enter" });
    expect(edits).toHaveLength(1);
    expect(edits[0].op).toMatchObject({ op: "transform.set",
      clip_id: "c1", values: { opacity: 0.4 } });
    expect(edits[0].opts).toBeUndefined(); // statics commit directly
  });

  it("linked scale commits ONE atomic transform.set for both axes", () => {
    mount();
    expect(screen.getByTestId("scale-link")).toBeTruthy();
    fireEvent.change(input("scale_x"), { target: { value: "1.5" } });
    fireEvent.keyDown(input("scale_x"), { key: "Enter" });
    expect(edits).toHaveLength(1);
    expect(edits[0].op).toMatchObject({ op: "transform.set",
      values: { scale_x: 1.5, scale_y: 1.5 } });
  });

  it("unlinked scale edits only the entered axis", () => {
    mount();
    fireEvent.click(screen.getByTestId("scale-link")); // unlink
    fireEvent.change(input("scale_y"), { target: { value: "0.5" } });
    fireEvent.keyDown(input("scale_y"), { key: "Enter" });
    expect(edits[0].op).toMatchObject({ values: { scale_y: 0.5 } });
  });

  it("rejects zero scale and out-of-range values without editing", () => {
    mount();
    fireEvent.change(input("scale_x"), { target: { value: "0" } });
    fireEvent.keyDown(input("scale_x"), { key: "Enter" });
    expect(edits).toEqual([]);
    expect(row("scale_x").textContent).toMatch(/scale of 0 collapses/);
    fireEvent.change(input("opacity"), { target: { value: "140" } });
    fireEvent.keyDown(input("opacity"), { key: "Enter" });
    expect(edits).toEqual([]);
    expect(row("opacity").textContent).toMatch(/above the maximum 1/);
    // negative scale remains valid (reflection)
    fireEvent.change(input("scale_x"), { target: { value: "-1" } });
    fireEvent.keyDown(input("scale_x"), { key: "Enter" });
    expect(edits).toHaveLength(1);
    expect(edits[0].op).toMatchObject({ values: { scale_x: -1, scale_y: -1 } });
  });

  it("validateEntry enforces canonical bounds", () => {
    expect(validateEntry("anchor_x", 2)).toMatch(/maximum 1/);
    expect(validateEntry("anchor_x", -0.1)).toMatch(/minimum 0/);
    expect(validateEntry("opacity", 1)).toBeNull();
    expect(validateEntry("scale_x", 0)).toMatch(/0 collapses/);
    expect(validateEntry("scale_x", -2)).toBeNull();
    expect(validateEntry("pos_x", Number.NaN)).toMatch(/finite/);
  });

  it("＋key stages a clip_local anim.set at the playhead", () => {
    mount();
    const btn = row("pos_y").querySelector("button[title*='insert a pos_y keyframe']")!;
    fireEvent.click(btn);
    expect(edits).toHaveLength(1);
    expect(edits[0].op).toMatchObject({ op: "anim.set", clip_id: "c1",
      param: "pos_y", frame: 10, frame_domain: "clip_local",
      value: 0, interp: "linear" });
    expect(edits[0].opts).toEqual({ stage: true }); // previewed first
  });

  it("reset rides transform.reset; interp edits the channel", () => {
    mount();
    const rst = row("pos_x").querySelector("button[title*='restore pos_x']")!;
    fireEvent.click(rst);
    expect(edits[0].op).toMatchObject({ op: "transform.reset",
      clip_id: "c1", params: ["pos_x"] });
    const sel = row("rotation_deg").querySelector(
      "select[aria-label='Rotation interpolation']")!;
    fireEvent.change(sel, { target: { value: "hold" } });
    expect(edits[1].op).toMatchObject({ op: "anim.interp",
      channel_id: "ch-an", interp: "hold" });
  });
});
