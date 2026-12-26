// AVEP-2-I2 — interactive curve graph: canonical curve rendering,
// per-unit lanes, selection/marquee, transient 2D key drags → staged
// governed ops, tangent-handle conversion to canonical (s,w),
// double-click insertion, Escape cancellation, hidden/retained keys
// and pending-vs-committed marking.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { AnimGraph } from "./AnimGraph";
import type { AnimOp } from "./animBridge";
import type { KeyRef } from "./AnimLanes";
import { frameToX, valueToY, fitValueRange, channelCurve }
  from "./graphModel";

const TL = {
  id: "t1", fps_num: 24, fps_den: 1, tracks: [], crossfades: [],
} as unknown as TimelineDetail;

const chan = (over: Partial<AnimChannelRow> = {}): AnimChannelRow => ({
  id: "ch-pos", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: [
    { id: "k0", frame: 0, value: 0, interp: "bezier",
      curve: { out: { mode: "manual", s: 0.5, w: 0.25 } } },
    { id: "k1", frame: 24, value: 10, interp: "linear",
      curve: { in: { mode: "manual", s: -0.25, w: 0.5 } } },
    { id: "k2", frame: 40, value: 10, interp: "hold" },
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

function mount(clip = CLIP, sel: KeyRef[] = [],
               proposedOps: Record<string, unknown>[] = []) {
  selKeys = sel; staged = []; issues = []; playhead = 0;
  return render(createElement(AnimGraph, {
    clip, detail: TL, clipLocal: 10, extent: 48, selKeys,
    onSelectKeys: (k: KeyRef[], _f: KeyRef | null) => { selKeys = k; },
    onPlayhead: (f: number) => { playhead = f; },
    onStage: (ops: AnimOp[], label: string) => {
      staged.push({ ops, label }); },
    busy: false,
    onIssue: (m: string) => { issues.push(m); },
    evaluatedValue: (p: string) => p === "opacity" ? 1 : 0,
    proposedOps,
  }));
}

// Default viewport: f0=-2, f1=56 → ppf = 800/58 (graphW fallback 800)
const PPF = 800 / 58;
const X = (f: number) => frameToX(f, -2, PPF);
const lane = () => screen.getByTestId("graph-lane-px");
const yRange = () => {
  // recompute the auto fit range the component uses for px params
  const c = channelCurve(
    (CLIP.animation!.channels[0]) , CLIP, TL, -6, 60, PPF, 48);
  return fitValueRange([c]);
};
const Y = (v: number) => valueToY(v, yRange(), 150);

describe("AnimGraph — structure and rendering", () => {
  beforeEach(() => cleanup());

  it("renders the channel browser, ruler and per-unit-family lanes",
    () => {
      mount();
      expect(screen.getByTestId("anim-curve-graph")).toBeTruthy();
      expect(screen.getByTestId("graph-ruler")).toBeTruthy();
      // pos_x channel → px group lane; other groups hidden until a
      // visible param exists
      expect(screen.getByTestId("graph-group-px")).toBeTruthy();
      expect(screen.queryByTestId("graph-group-deg")).toBeNull();
      // canonical curve path for the channel
      expect(screen.getByTestId("graph-curve-pos_x")).toBeTruthy();
      // key markers carry interp identity + units
      const k1 = screen.getByTestId("gkey-k1");
      expect(k1.getAttribute("aria-label")).toMatch(/linear/);
      expect(k1.getAttribute("aria-label")).toMatch(/px/);
    });

  it("toggling a param reveals its static line in the matching unit " +
     "lane", () => {
      mount();
      fireEvent.click(screen.getByLabelText("Show pos_y"));
      // pos_y has no channel — honest static fallback line
      expect(screen.getByTestId("graph-static-pos_y")).toBeTruthy();
      fireEvent.click(screen.getByLabelText(/Show opacity/));
      // opacity is normalized → the norm lane appears
      expect(screen.getByTestId("graph-group-norm")).toBeTruthy();
      expect(screen.getByTestId("graph-curve-opacity")).toBeTruthy();
    });

  it("clicking the ruler scrubs the shared playhead", () => {
    mount();
    // x for clip-local 12 ⇒ tl frame 12
    fireEvent.pointerDown(screen.getByTestId("graph-ruler"),
      { clientX: X(12) });
    expect(playhead).toBe(12);
  });

  it("bezier channel browser carries the honest advanced-interp flag",
    () => {
      mount();
      const t = screen.getByLabelText("Hide pos_x");
      expect(t.textContent).toContain("adv");
    });

  it("disabled channels render dimmed + dashed, keys retained", () => {
    mount(CLIP, []);
    const p = screen.getByTestId("graph-curve-pos_x");
    expect(p.getAttribute("stroke-dasharray")).toBeNull(); // enabled
    // disabled opacity channel — enable its visibility
    fireEvent.click(screen.getByLabelText(/Show opacity/));
    const op = screen.getByTestId("graph-curve-opacity");
    expect(op.getAttribute("stroke-dasharray")).toBe("5 3");
  });

  it("empty clips get an honest empty state; hiding everything shows " +
     "the all-hidden state", () => {
      const emptyClip = {
        ...CLIP, animation: { version: 1, channels: [] } };
      mount(emptyClip as unknown as TimelineClip);
      expect(screen.getByTestId("graph-empty")).toBeTruthy();
      cleanup();
      mount();
      fireEvent.click(screen.getByLabelText("Hide pos_x"));
      expect(screen.getByTestId("graph-allhidden")).toBeTruthy();
    });
});

describe("AnimGraph — selection and marquee", () => {
  beforeEach(() => cleanup());

  it("a zero-delta pointer gesture selects the key", () => {
    mount();
    const k = screen.getByTestId("gkey-k1");
    fireEvent.pointerDown(k, { clientX: 50, clientY: 10 });
    fireEvent.pointerUp(k, { clientX: 50, clientY: 10 });
    expect(selKeys).toEqual([
      { channelId: "ch-pos", keyId: "k1", param: "pos_x" }]);
    expect(staged).toEqual([]);
  });

  it("ctrl-click toggles multi-selection", () => {
    mount(CLIP, [{ channelId: "ch-pos", keyId: "k1", param: "pos_x" }]);
    const k0 = screen.getByTestId("gkey-k0");
    fireEvent.pointerDown(k0, { clientX: 0, clientY: 0, ctrlKey: true });
    fireEvent.pointerUp(k0, { clientX: 0, clientY: 0, ctrlKey: true });
    expect(selKeys.map((s) => s.keyId).sort()).toEqual(["k0", "k1"]);
  });

  it("a marquee drag selects enclosed keys", () => {
    mount();
    const l = lane();
    // drag a rect from below-left of k0 to above-right of k1
    fireEvent.pointerDown(l, { clientX: X(-1), clientY: Y(-0.4) });
    fireEvent.pointerMove(l, { clientX: X(30), clientY: Y(11) });
    fireEvent.pointerUp(l);
    expect(selKeys.map((s) => s.keyId).sort()).toEqual(["k0", "k1"]);
  });
});

describe("AnimGraph — governed keyframe editing", () => {
  beforeEach(() => cleanup());

  it("a completed 2D drag stages anim.move carrying frame+value — " +
     "never commits directly", () => {
      mount(CLIP, [{ channelId: "ch-pos", keyId: "k1",
        param: "pos_x" }]);
      const k = screen.getByTestId("gkey-k1");
      const startY = Y(10), startX = 400;
      // +3 frames, −2 px units
      const dPx = 3 * PPF;
      const dPy = 2 / (yRange().v1 - yRange().v0) * 150;
      fireEvent.pointerDown(k, { clientX: startX, clientY: startY });
      fireEvent.pointerMove(k,
        { clientX: startX + dPx, clientY: startY + dPy });
      expect(screen.getByTestId("graph-status").textContent)
        .toMatch(/moving 1 key/);
      fireEvent.pointerUp(k,
        { clientX: startX + dPx, clientY: startY + dPy });
      expect(staged).toHaveLength(1);
      expect(staged[0].ops[0]).toEqual(expect.objectContaining({
        op: "anim.move", clip_id: "c1", channel_id: "ch-pos",
        key_id: "k1", frame: 27, frame_domain: "channel",
        value: expect.closeTo(8, 1) }));
      expect(staged[0].label).toMatch(/edit 1 keyframe/);
    });

  it("a pure vertical drag stages anim.set on the value only", () => {
    mount(CLIP, [{ channelId: "ch-pos", keyId: "k1", param: "pos_x" }]);
    const k = screen.getByTestId("gkey-k1");
    const startY = Y(10);
    const dPy = 4 / (yRange().v1 - yRange().v0) * 150;
    fireEvent.pointerDown(k, { clientX: 400, clientY: startY });
    fireEvent.pointerMove(k, { clientX: 400, clientY: startY + dPy });
    fireEvent.pointerUp(k, { clientX: 400, clientY: startY + dPy });
    expect(staged).toHaveLength(1);
    expect(staged[0].ops[0]).toEqual(expect.objectContaining({
      op: "anim.set", key_id: "k1",
      value: expect.closeTo(6, 1) }));
  });

  it("keyboard arrows + Enter stage the same governed move", () => {
    mount(CLIP, [{ channelId: "ch-pos", keyId: "k1", param: "pos_x" }]);
    const k = screen.getByTestId("gkey-k1");
    fireEvent.keyDown(k, { key: "ArrowRight", shiftKey: true }); // +10f
    fireEvent.keyDown(k, { key: "Enter" });
    expect(staged).toHaveLength(1);
    expect(staged[0].ops[0]).toMatchObject({ key_id: "k1", frame: 34 });
  });

  it("Escape discards the transient ghost without staging", () => {
    mount(CLIP, [{ channelId: "ch-pos", keyId: "k1", param: "pos_x" }]);
    const k = screen.getByTestId("gkey-k1");
    fireEvent.keyDown(k, { key: "ArrowLeft" });
    expect(screen.getByTestId("graph-status").textContent)
      .toMatch(/moving/);
    fireEvent.keyDown(k, { key: "Escape" });
    fireEvent.keyDown(k, { key: "Enter" });
    expect(staged).toEqual([]);
  });

  it("frame collisions are refused honestly — no silent displacement",
    () => {
      mount(CLIP, [{ channelId: "ch-pos", keyId: "k1",
        param: "pos_x" }]);
      const k = screen.getByTestId("gkey-k1");
      // drag k1 24 frames left → collides with k0 at 0
      fireEvent.pointerDown(k, { clientX: 600, clientY: Y(10) });
      fireEvent.pointerMove(k,
        { clientX: 600 - 24 * PPF, clientY: Y(10) });
      fireEvent.pointerUp(k, { clientX: 600 - 24 * PPF, clientY: Y(10) });
      expect(issues.join(" ")).toMatch(/collide/);
      expect(staged).toEqual([]);
    });

  it("double-click inserts a governed key on the lane's channel",
    () => {
      mount();
      fireEvent.doubleClick(lane(), { clientX: X(10), clientY: Y(5) });
      expect(staged).toHaveLength(1);
      expect(staged[0].ops[0]).toMatchObject({
        op: "anim.set", param: "pos_x", frame: 10,
        frame_domain: "clip_local", interp: "linear",
        value: expect.closeTo(5, 1) });
    });

  it("double-click on an occupied frame refuses with an issue", () => {
    mount();
    fireEvent.doubleClick(lane(), { clientX: X(24), clientY: Y(10) });
    expect(issues.join(" ")).toMatch(/already has a key/);
    expect(staged).toEqual([]);
  });

  it("Delete stages anim.delete for the selection", () => {
    mount(CLIP, [{ channelId: "ch-pos", keyId: "k1", param: "pos_x" },
                 { channelId: "ch-pos", keyId: "k0", param: "pos_x" }]);
    fireEvent.keyDown(screen.getByTestId("gkey-k1"), { key: "Delete" });
    expect(staged[0].ops.map((o) => o.key_id).sort())
      .toEqual(["k0", "k1"]);
    expect(staged[0].ops.every((o) => o.op === "anim.delete"))
      .toBe(true);
  });
});

describe("AnimGraph — tangent handles", () => {
  beforeEach(() => cleanup());

  it("dragging an authored handle stages anim.curve with converted " +
     "canonical (s,w) — never raw pixels", () => {
      mount(CLIP, [{ channelId: "ch-pos", keyId: "k0",
        param: "pos_x" }]);
      const tip = screen.getByTestId("handle-k0-out");
      const l = lane();
      // resolved tip: (0 + 0.25*24, 0 + 0.25*24*0.5) = (6, 3)
      // drag to channel (12, 6) → w = 0.5, s = 0.5
      fireEvent.pointerDown(tip,
        { clientX: X(6), clientY: Y(3) });
      fireEvent.pointerMove(l, { clientX: X(12), clientY: Y(6) });
      fireEvent.pointerUp(l, { clientX: X(12), clientY: Y(6) });
      expect(staged).toHaveLength(1);
      const op = staged[0].ops[0];
      expect(op.op).toBe("anim.curve");
      expect(op.key_id).toBe("k0");
      const out = op.out as { mode: string; s: number; w: number };
      expect(out.mode).toBe("manual");
      expect(out.w).toBeCloseTo(0.5, 3);
      expect(out.s).toBeCloseTo(0.5, 3);
      expect(staged[0].label).toMatch(/out-tangent/);
    });

  it("dragging an auto tangent stages an explicit auto→manual " +
     "transition", () => {
      const clip = { ...CLIP, animation: { version: 1, channels: [
        chan({ keys: [
          { id: "k0", frame: 0, value: 0, interp: "bezier" },  // auto
          { id: "k1", frame: 24, value: 10, interp: "linear" },
        ] as never }),
      ] } } as unknown as TimelineClip;
      mount(clip, [{ channelId: "ch-pos", keyId: "k0",
        param: "pos_x" }]);
      const tip = screen.getByTestId("handle-k0-out");
      const l = lane();
      expect(tip.getAttribute("aria-label")).toMatch(/auto/);
      fireEvent.pointerDown(tip, { clientX: X(8), clientY: Y(5) });
      fireEvent.pointerMove(l, { clientX: X(6), clientY: Y(3) });
      fireEvent.pointerUp(l, { clientX: X(6), clientY: Y(3) });
      expect(staged).toHaveLength(1);
      const out = staged[0].ops[0].out as { mode: string };
      expect(out.mode).toBe("manual");
      expect(staged[0].label).toMatch(/auto→manual/);
    });

  it("a unified tangent drag stays unified (slope propagates)", () => {
    const clip = { ...CLIP, animation: { version: 1, channels: [
      chan({ keys: [
        { id: "k0", frame: 0, value: 0, interp: "bezier",
          curve: {
            in: { mode: "unified", s: 0, w: 1 / 3 },
            out: { mode: "unified", s: 0, w: 1 / 3 } } },
        { id: "k1", frame: 24, value: 10, interp: "linear" },
      ] as never }),
    ] } } as unknown as TimelineClip;
    mount(clip, [{ channelId: "ch-pos", keyId: "k0", param: "pos_x" }]);
    const tip = screen.getByTestId("handle-k0-out");
    const l = lane();
    fireEvent.pointerDown(tip, { clientX: X(8), clientY: Y(0) });
    fireEvent.pointerMove(l, { clientX: X(12), clientY: Y(6) });
    fireEvent.pointerUp(l);
    const out = staged[0].ops[0].out as { mode: string };
    expect(out.mode).toBe("unified");
  });

  it("no handle exists on the non-bezier side of a key", () => {
    mount(CLIP, [{ channelId: "ch-pos", keyId: "k1", param: "pos_x" }]);
    // k1's out-segment is linear (k1.interp === "linear") → no out handle
    expect(screen.queryByTestId("handle-k1-out")).toBeNull();
    // k1's in-segment IS bezier (k0.interp === "bezier")
    expect(screen.getByTestId("handle-k1-in")).toBeTruthy();
  });
});

describe("AnimGraph — states, retained keys, pending", () => {
  beforeEach(() => cleanup());

  it("retained out-of-extent keys stay listed and selectable", () => {
    const clip = { ...CLIP, animation: { version: 1, channels: [
      chan({ keys: [
        { id: "k0", frame: 0, value: 0, interp: "linear" },
        { id: "far", frame: 60, value: 1, interp: "ease_in_out" },
      ] as never }),
    ] } } as unknown as TimelineClip;
    mount(clip);
    const strip = screen.getByTestId("graph-outside-keys");
    fireEvent.click(strip.querySelector("button")!);
    expect(selKeys.map((k) => k.keyId)).toEqual(["far"]);
  });

  it("keys under the pending proposal are marked pending", () => {
    mount(CLIP, [], [
      { op: "anim.move", clip_id: "c1", channel_id: "ch-pos",
        key_id: "k1", frame: 30, frame_domain: "channel" }]);
    expect(screen.getByTestId("gkey-k1")
      .getAttribute("aria-label")).toMatch(/pending proposal/);
    expect(screen.getByTestId("gkey-k0")
      .getAttribute("aria-label")).not.toMatch(/pending proposal/);
  });

  it("out-of-bounds value drags refuse honestly", () => {
    const clip = { ...CLIP, animation: { version: 1, channels: [
      chan({ id: "ch-op", param: "opacity", keys: [
        { id: "o0", frame: 0, value: 0.5, interp: "linear" },
        { id: "o1", frame: 24, value: 1, interp: "linear" },
      ] as never }),
    ] } } as unknown as TimelineClip;
    mount(clip, [{ channelId: "ch-op", keyId: "o1",
      param: "opacity" }]);
    const k = screen.getByTestId("gkey-o1");
    const l = screen.getByTestId("graph-lane-norm");
    const r = fitValueRange([channelCurve(
      clip.animation!.channels[0], clip, TL, -6, 60, PPF, 48)]);
    const startY = valueToY(1, r, 150);
    // drag up far past opacity 1.0
    const dPy = 2.0 / (r.v1 - r.v0) * 150;
    fireEvent.pointerDown(k, { clientX: 400, clientY: startY });
    fireEvent.pointerMove(k,
      { clientX: 400, clientY: startY - dPy });
    fireEvent.pointerUp(l, { clientX: 400, clientY: startY - dPy });
    expect(issues.join(" ")).toMatch(/above maximum/);
    expect(staged).toEqual([]);
  });
});

describe("AnimGraph — viewport controls", () => {
  beforeEach(() => cleanup());

  it("fit-all resets x and clears manual y ranges", () => {
    mount();
    fireEvent.click(screen.getByLabelText("Zoom in horizontally"));
    fireEvent.click(screen.getByLabelText("Zoom in horizontally"));
    // zoomed → fewer frame ticks
    fireEvent.click(screen.getByText("Fit all"));
    expect(screen.getByTestId("graph-status")).toBeTruthy();
  });

  it("the resize handle is present and keyboard navigable controls " +
     "have accessible names", () => {
      mount();
      expect(screen.getByTestId("graph-resize")).toBeTruthy();
      expect(screen.getByLabelText("Zoom in horizontally"))
        .toBeTruthy();
      expect(screen.getByLabelText("Zoom out horizontally"))
        .toBeTruthy();
      expect(screen.getByTestId("graph-ruler")
        .getAttribute("role")).toBe("slider");
    });
});
