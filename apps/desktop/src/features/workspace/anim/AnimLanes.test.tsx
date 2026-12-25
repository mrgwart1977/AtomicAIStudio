// AVEP-1-I5 — graphical lanes: selection, transient drag gestures →
// staged governed proposals, Escape cancellation, snapping, hidden
// keys and compatible multi-key editing.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { AnimLanes, type KeyRef } from "./AnimLanes";
import type { AnimOp } from "./animBridge";

const TL = {
  id: "t1", fps_num: 24, fps_den: 1, tracks: [], crossfades: [],
} as unknown as TimelineDetail;

const chan = (over: Partial<AnimChannelRow> = {}): AnimChannelRow => ({
  id: "ch-pos", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: [
    { id: "k0", frame: 0, value: 0, interp: "linear" },
    { id: "k1", frame: 24, value: 10, interp: "hold" },
  ] as never,
  ...over,
} as AnimChannelRow);

const CLIP = {
  id: "c1", timeline_id: "t1", track_id: "v1", start_frames: 0,
  in_frame: 0, src_frames: 48, src_fps_num: 24, src_fps_den: 1,
  animation: { version: 1, channels: [
    chan(),
    chan({ id: "ch-op", param: "opacity", enabled: false,
      keys: [] as never }),
  ] },
} as unknown as TimelineClip;

let selKeys: KeyRef[];
let staged: { ops: AnimOp[]; label: string }[];
let issues: string[];
let playhead: number;

function mount(clip = CLIP, sel: KeyRef[] = []) {
  selKeys = sel;
  staged = []; issues = []; playhead = 0;
  return render(createElement(AnimLanes, {
    clip, detail: TL, clipLocal: 10, extent: 48,
    selKeys,
    onSelectKeys: (k, _f) => { selKeys = k; },
    onPlayhead: (f) => { playhead = f; },
    onStage: (ops, label) => { staged.push({ ops, label }); },
    busy: false,
    onIssue: (m) => { issues.push(m); },
    evaluatedValue: (p) => p === "opacity" ? 1 : 0,
  }));
}

const keyBtn = (param: string, keyId: string) =>
  screen.getByTestId(`glane-${param}`)
    .querySelector(`button[aria-label*='${keyId}']`)!;

describe("AnimLanes — structure and selection", () => {
  beforeEach(() => cleanup());

  it("renders the ruler plus all eight canonical lanes", () => {
    mount();
    expect(screen.getByTestId("lane-ruler")).toBeTruthy();
    for (const p of ["pos_x", "pos_y", "scale_x", "scale_y",
                     "rotation_deg", "anchor_x", "anchor_y", "opacity"]) {
      expect(screen.getByTestId(`glane-${p}`)).toBeTruthy();
    }
    // markers show interpolation glyphs — k0 linear ◆, k1 hold ■
    const k0 = keyBtn("pos_x", "k0");
    const k1 = keyBtn("pos_x", "k1");
    expect(k0.textContent).toBe("◆");
    expect(k1.textContent).toBe("■");
    expect(k0.getAttribute("aria-label")).toMatch(/linear/);
    expect(k1.getAttribute("aria-label")).toMatch(/hold/);
  });

  it("a zero-delta pointer gesture selects the key", () => {
    mount();
    fireEvent.pointerDown(keyBtn("pos_x", "k0"), { clientX: 50 });
    fireEvent.pointerUp(keyBtn("pos_x", "k0"), { clientX: 50 });
    expect(selKeys).toEqual([
      { channelId: "ch-pos", keyId: "k0", param: "pos_x" }]);
    expect(staged).toEqual([]); // selection alone stages nothing
  });

  it("clicking the ruler scrubs the shared playhead", () => {
    mount();
    const ruler = screen.getByTestId("lane-ruler");
    // ppf = 8 → x=96px ⇒ clip-local 12 ⇒ tl frame 12
    fireEvent.pointerDown(ruler, { clientX: 96 });
    expect(playhead).toBe(12);
  });
});

describe("AnimLanes — governed dragging", () => {
  beforeEach(() => cleanup());

  it("a completed drag stages anim.move ops — never commits directly", () => {
    mount();
    const k = keyBtn("pos_x", "k1");
    // k1 at disp 24; ppf 8 → +24px = +3f, snapped to a whole frame
    fireEvent.pointerDown(k, { clientX: 200 });
    fireEvent.pointerMove(k, { clientX: 224 });
    expect(screen.getByTestId("ghost-note").textContent)
      .toMatch(/Moving 1 key \+3f/);
    fireEvent.pointerUp(k, { clientX: 224 });
    expect(staged).toHaveLength(1);
    expect(staged[0].ops).toEqual([
      expect.objectContaining({ op: "anim.move", clip_id: "c1",
        channel_id: "ch-pos", key_id: "k1", frame: 27,
        frame_domain: "channel" })]);
    expect(staged[0].label).toMatch(/move 1 keyframe/);
    expect(screen.queryByTestId("ghost-note")).toBeNull();
  });

  it("snapping lands on a neighboring key position within the window", () => {
    mount();
    const k = keyBtn("pos_x", "k1");
    // drag from 24 toward 0: +1px past -24f puts the anchor inside the
    // snap window of the k0 edge at 0 (snap radius 6px)
    fireEvent.pointerDown(k, { clientX: 300 });
    fireEvent.pointerMove(k, { clientX: 300 - 24 * 8 + 5 });
    fireEvent.pointerUp(k, { clientX: 300 - 24 * 8 + 5 });
    // 24 - 24 = 0 target; k1 can't occupy k0's frame without replace →
    // the collision is reported and nothing is staged.
    expect(issues.join(" ")).toMatch(/collide/);
    expect(staged).toEqual([]);
  });

  it("Escape discards the transient gesture without staging", () => {
    mount(CLIP, [{ channelId: "ch-pos", keyId: "k1", param: "pos_x" }]);
    const k = keyBtn("pos_x", "k1");
    fireEvent.keyDown(k, { key: "ArrowRight" }); // ghost +1f
    expect(screen.getByTestId("ghost-note")).toBeTruthy();
    fireEvent.keyDown(k, { key: "Escape" });
    expect(screen.queryByTestId("ghost-note")).toBeNull();
    expect(staged).toEqual([]); // nothing staged, nothing lost
  });

  it("keyboard arrows + Enter stage the same governed move", () => {
    mount(CLIP, [{ channelId: "ch-pos", keyId: "k1", param: "pos_x" }]);
    const k = keyBtn("pos_x", "k1");
    fireEvent.keyDown(k, { key: "ArrowRight", shiftKey: true }); // +10
    fireEvent.keyDown(k, { key: "Enter" });
    expect(staged).toHaveLength(1);
    expect(staged[0].ops[0]).toMatchObject({ key_id: "k1", frame: 34 });
  });

  it("refuses to drop a key before clip frame 0 — honest issue", () => {
    mount(CLIP, [{ channelId: "ch-pos", keyId: "k0", param: "pos_x" }]);
    const k = keyBtn("pos_x", "k0");
    fireEvent.keyDown(k, { key: "ArrowLeft" });
    fireEvent.keyDown(k, { key: "Enter" });
    expect(issues.join(" ")).toMatch(/before clip frame 0/);
    expect(staged).toEqual([]);
  });
});

describe("AnimLanes — multi-key + hidden keys", () => {
  beforeEach(() => cleanup());

  const SEL2 = [
    { channelId: "ch-pos", keyId: "k0", param: "pos_x" },
    { channelId: "ch-pos", keyId: "k1", param: "pos_x" },
  ];

  it("multi-selection shows the shared-edit bar; Δ keeps offsets", () => {
    mount(CLIP, SEL2);
    const bar = screen.getByTestId("multikeys-bar");
    fireEvent.change(bar.querySelector(
      "input[aria-label='Move selected keyframes by frames']")!,
      { target: { value: "4" } });
    fireEvent.click(bar.querySelector("button")!); // apply Δ
    expect(staged).toHaveLength(1);
    const frames = staged[0].ops.map((o) => o.frame).sort((a, b) => a - b);
    expect(frames).toEqual([4, 28]); // k0 0→4, k1 24→28 — offset kept
    expect(staged[0].ops.every(
      (o) => o.frame_domain === "channel")).toBe(true);
  });

  it("shared interp stages one anim.interp op per selected key", () => {
    mount(CLIP, SEL2);
    const bar = screen.getByTestId("multikeys-bar");
    fireEvent.change(bar.querySelector(
      "select[aria-label='Interpolation for selected keyframes']")!,
      { target: { value: "ease_in_out" } });
    expect(staged).toHaveLength(1);
    expect(staged[0].ops).toHaveLength(2);
    expect(staged[0].ops.every(
      (o) => o.op === "anim.interp" &&
        o.interp === "ease_in_out")).toBe(true);
  });

  it("multi-delete stages anim.delete ops for the whole selection", () => {
    mount(CLIP, SEL2);
    const bar = screen.getByTestId("multikeys-bar");
    fireEvent.click(bar.querySelector("button:last-of-type")!);
    expect(staged[0].ops.map((o) => o.key_id)).toEqual(["k0", "k1"]);
    expect(staged[0].ops.every((o) => o.op === "anim.delete")).toBe(true);
  });

  it("Delete key on a focused selected key also stages deletion", () => {
    mount(CLIP, SEL2);
    fireEvent.keyDown(keyBtn("pos_x", "k0"), { key: "Delete" });
    expect(staged[0].ops).toHaveLength(2);
  });

  it("retained out-of-extent keys stay visible and selectable", () => {
    const clip = { ...CLIP, animation: { version: 1, channels: [
      chan({ keys: [
        { id: "kFar", frame: 60, value: 1, interp: "ease_in_out" },
      ] as never }),
    ] } } as unknown as TimelineClip;
    mount(clip);
    const box = screen.getByTestId("outside-keys");
    const btn = box.querySelector("button")!;
    expect(btn.textContent).toMatch(/◈/);
    fireEvent.click(btn);
    expect(selKeys.map((k) => k.keyId)).toEqual(["kFar"]);
  });

  it("double-click on a lane background stages an anim.set add-key", () => {
    mount();
    const lane = screen.getByTestId("glane-pos_y")
      .querySelector("div.absolute.inset-0")!;
    // lane inner area: x=80px ⇒ clip-local 10 snapped
    fireEvent.doubleClick(lane, { clientX: 80 });
    expect(staged).toHaveLength(1);
    expect(staged[0].ops[0]).toMatchObject({ op: "anim.set",
      param: "pos_y", frame: 10, frame_domain: "clip_local",
      interp: "linear" });
    expect(staged[0].label).toMatch(/add a pos_y keyframe/);
  });
});
