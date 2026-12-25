// AVEP-1-I5 — lane model: displayed/stored frame mapping, snapping,
// multi-key move resolution, collisions and op construction.
import { describe, expect, it } from "vitest";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import {
  addKeyOp, channelCoord, collisionAt, interpGlyph, laneViews,
  moveOps, movePlan, snapFrame,
} from "./laneModel";

const TL = { fps_num: 24, fps_den: 1 } as Pick<
  TimelineDetail, "fps_num" | "fps_den">;

const chan = (over: Partial<AnimChannelRow> = {}): AnimChannelRow => ({
  id: "ch1", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: [
    { id: "k0", frame: 0, value: 0, interp: "linear" },
    { id: "k1", frame: 24, value: 10, interp: "hold" },
  ] as never,
  ...over,
} as AnimChannelRow);

const clipWith = (channels: AnimChannelRow[]): TimelineClip => ({
  id: "c1", timeline_id: "t1", start_frames: 0, in_frame: 0,
  src_frames: 48, src_fps_num: 24, src_fps_den: 1,
  animation: { version: 1, channels },
}) as TimelineClip;

describe("laneViews / channelCoord", () => {
  it("maps clip_local keys to stored+origin display coordinates", () => {
    const c = clipWith([chan({ origin_tl_frames: 10 })]);
    const [lane] = laneViews(c, TL, 48);
    expect(lane.param).toBe("pos_x");
    expect(lane.animated).toBe(true);
    // stored 0 → coord 10, disp 10
    expect(lane.keys[0]).toMatchObject(
      { coord: 10, stored: 0, inClip: true });
    expect(lane.keys[1]).toMatchObject(
      { coord: 34, stored: 24, interp: "hold" });
  });

  it("marks out-of-extent keys as retained (not in-clip)", () => {
    const c = clipWith([chan({ keys: [
      { id: "k0", frame: 0, value: 0, interp: "linear" },
      { id: "kx", frame: 60, value: 1, interp: "linear" },
    ] as never })]);
    const [lane] = laneViews(c, TL, 48);
    expect(lane.keys[1].inClip).toBe(false);
    expect(lane.keys[1].disp).toBe(60);
  });

  it("produces no clip-local coordinate for reserved domains", () => {
    const c = clipWith([chan({ time_domain: "composition" })]);
    const [lane] = laneViews(c, TL, 48);
    expect(lane.editable).toBe(false);
    expect(lane.keys[0].disp).toBeNull();
    expect(channelCoord(
      chan({ time_domain: "composition" }), 5)).toBeNull();
  });

  it("always returns all eight canonical lanes incl. empty params", () => {
    const lanes = laneViews(clipWith([]), TL, 48);
    expect(lanes.map((l) => l.param)).toEqual([
      "pos_x", "pos_y", "scale_x", "scale_y", "rotation_deg",
      "anchor_x", "anchor_y", "opacity"]);
    expect(lanes.every((l) => l.editable && !l.animated)).toBe(true);
  });
});

describe("interpGlyph", () => {
  it("gives a distinct non-color marker per mode", () => {
    expect(interpGlyph("hold").glyph).toBe("■");
    expect(interpGlyph("linear").glyph).toBe("◆");
    expect(interpGlyph("ease_in_out").glyph).toBe("◈");
    expect(interpGlyph("bezier").label).toBe("bezier");
  });
});

describe("snapFrame", () => {
  it("snaps to a target within the window, else to the frame grid", () => {
    expect(snapFrame(23.4, [24, 0], 1)).toEqual(
      { frame: 24, snappedTo: "key" });
    expect(snapFrame(23.4, [10, 40], 1)).toEqual(
      { frame: 23, snappedTo: "frame" });
    expect(snapFrame(-0.5, [0], 1)).toEqual(
      { frame: 0, snappedTo: "key" });
    expect(snapFrame(-3, [10], 1)).toEqual(
      { frame: 0, snappedTo: "frame" }); // never negative
  });
});

describe("movePlan", () => {
  const keys = (c: TimelineClip, p = "pos_x") =>
    laneViews(c, TL, 48).find((l) => l.param === p)!.keys;

  it("moves a clip_local key 1:1 in display space", () => {
    const c = clipWith([chan()]);
    const plan = movePlan(c, TL, keys(c),
      c.animation!.channels as AnimChannelRow[], 5);
    expect(plan.issues).toEqual([]);
    // k0: disp 0 → 5, stored 0+5=5; k1: disp 24 → 29, stored 29
    expect(plan.moved.map((m) => [m.keyId, m.stored, m.coord, m.disp]))
      .toEqual([["k0", 5, 5, 5], ["k1", 29, 29, 29]]);
  });

  it("preserves relative offsets across channels in a multi-key move", () => {
    const c = clipWith([
      chan(),
      chan({ id: "ch2", param: "opacity", keys: [
        { id: "ko", frame: 10, value: 1, interp: "linear" },
      ] as never }),
    ]);
    const sel = [keys(c)[1], keys(c, "opacity")[0]];
    const plan = movePlan(c, TL, sel,
      c.animation!.channels as AnimChannelRow[], -4);
    expect(plan.issues).toEqual([]);
    expect(plan.moved.map((m) => [m.keyId, m.stored]))
      .toEqual([["k1", 20], ["ko", 6]]);
  });

  it("rejects a move that would land before clip frame 0", () => {
    const c = clipWith([chan()]);
    const plan = movePlan(c, TL, [keys(c)[0]],
      c.animation!.channels as AnimChannelRow[], -1);
    expect(plan.moved).toEqual([]);
    expect(plan.issues[0]).toMatch(/before clip frame 0/);
  });

  it("rejects non-integral source_content mappings instead of rounding", () => {
    // src 30fps in a 24fps timeline: only clip-local frames mapping to
    // integral source frames are legal targets.
    const sc = chan({ id: "chs", time_domain: "source_content",
      keys: [{ id: "ks", frame: 0, value: 0, interp: "linear" }] as never });
    const c = clipWith([sc]);
    (c as { src_fps_num: number }).src_fps_num = 30;
    const plan = movePlan(c, TL,
      laneViews(c, TL, 48)[0].keys,
      [sc], 1); // disp 0→1 → sf = 1*30/24 = 1.25 → non-integral
    expect(plan.moved).toEqual([]);
    expect(plan.issues[0]).toMatch(/fractional source frame/);
    const plan4 = movePlan(c, TL,
      laneViews(c, TL, 48)[0].keys, [sc], 4); // 4*30/24 = 5 → integral
    expect(plan4.moved[0]).toMatchObject(
      { keyId: "ks", stored: 5, coord: 5, disp: 4 });
  });

  it("reports reserved domains and missing channels", () => {
    const rsv = chan({ id: "chr", time_domain: "normalized" });
    const c = clipWith([rsv]);
    const plan = movePlan(c, TL, laneViews(c, TL, 48)[0].keys,
      [rsv], 2);
    expect(plan.issues[0]).toMatch(/reserved|read-only/);
    const ghost = laneViews(c, TL, 48)[0].keys;
    const plan2 = movePlan(c, TL, ghost, [], 2); // channels gone
    expect(plan2.issues[0]).toMatch(/no longer exists/);
  });
});

describe("collisionAt / moveOps / addKeyOp", () => {
  it("detects same-channel stored-frame collisions", () => {
    expect(collisionAt(chan(), "k0", 24)).toBe("k1");
    expect(collisionAt(chan(), "k0", 5)).toBeNull();
    expect(collisionAt(chan(), "k0", 0)).toBeNull(); // itself excluded
  });

  it("emits channel-domain move ops; replace only when authorized", () => {
    const ops = moveOps("c1", [{ channelId: "ch1", keyId: "k0",
      param: "pos_x", stored: 5, coord: 5, disp: 5 }]);
    expect(ops[0]).toMatchObject({ op: "anim.move", clip_id: "c1",
      channel_id: "ch1", key_id: "k0", frame: 5,
      frame_domain: "channel" });
    expect(ops[0].replace).toBeUndefined();
    const ops2 = moveOps("c1", [{ channelId: "ch1", keyId: "k0",
      param: "pos_x", stored: 5, coord: 5, disp: 5 }],
      { replace: true });
    expect(ops2[0].replace).toBe(true);
  });

  it("stages param-scoped clip_local add-key ops", () => {
    expect(addKeyOp("c1", "opacity", 12, 0.5, "ease_in_out"))
      .toMatchObject({ op: "anim.set", clip_id: "c1", param: "opacity",
        frame: 12, frame_domain: "clip_local", value: 0.5,
        interp: "ease_in_out" });
  });
});
