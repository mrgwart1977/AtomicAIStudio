// AVEP-2-I3 — advanced-operation client helpers: canonical selection
// grouping (deterministic lane order), the versioned clipboard payload
// (relative timing + per-domain fps capture + refusals), and the
// duplicate-op builder — pure construction, never planning authority.
import { describe, expect, it } from "vitest";
import type {
  AnimChannelRow, TimelineClip,
} from "../../../api/types";
import {
  animClipboard, buildClipboard, duplicateOp, groupTargets,
  selectionSpan,
} from "./animOps";

const CH = (over: Partial<AnimChannelRow> = {}): AnimChannelRow => ({
  id: "ch-x", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 4,
  keys: [
    { id: "k0", frame: 0, value: 0, interp: "linear" },
    { id: "k1", frame: 12, value: 12, interp: "bezier",
      curve: { out: { mode: "manual", s: 1, w: 0.3 } } },
    { id: "k2", frame: 36, value: 0, interp: "linear" },
  ],
  ...over,
}) as AnimChannelRow;

const CHY = CH({ id: "ch-y", param: "pos_y", keys: [
  { id: "y0", frame: 8, value: 0, interp: "linear" },
  { id: "y1", frame: 20, value: 20, interp: "linear" },
] }) as AnimChannelRow;

const CLIP = {
  id: "c1", start_frames: 48, in_frame: 10, src_fps_num: 30,
  src_fps_den: 1,
  animation: { version: 1, channels: [CH(), CHY] },
} as unknown as TimelineClip;
const TL = { fps_num: 24, fps_den: 1 };

const ref = (channelId: string, keyId: string, param: string) =>
  ({ channelId, keyId, param });

describe("groupTargets — canonical selection grouping", () => {
  it("groups per channel in deterministic lane order with sorted ids",
    () => {
      const t = groupTargets(CLIP, [
        ref("ch-y", "y1", "pos_y"), ref("ch-x", "k2", "pos_x"),
        ref("ch-x", "k0", "pos_x"), ref("ch-y", "y0", "pos_y")]);
      expect(t.map((x) => x.channelId)).toEqual(["ch-x", "ch-y"]);
      expect(t[0].keyIds).toEqual(["k0", "k2"]);  // stored-frame order
      expect(t[1].keyIds).toEqual(["y0", "y1"]);
    });

  it("drops unknown channels and stale key ids — the authoritative "
      + "planner still sees only real identities", () => {
      const t = groupTargets(CLIP, [
        ref("gone", "k0", "pos_x"), ref("ch-x", "gone", "pos_x"),
        ref("ch-x", "k1", "pos_x")]);
      expect(t).toEqual([{ channelId: "ch-x", keyIds: ["k1"] }]);
    });
});

describe("buildClipboard — versioned payload", () => {
  it("captures canonical identity, relative timing and domain fps",
    () => {
      const data = buildClipboard(CLIP, TL, [
        ref("ch-x", "k0", "pos_x"), ref("ch-x", "k1", "pos_x"),
        ref("ch-x", "k2", "pos_x")]);
      expect(typeof data).not.toBe("string");
      const d = data as Exclude<typeof data, string>;
      expect(d.version).toBe(1);
      expect(d.key_count).toBe(3);
      expect(d.channels).toHaveLength(1);
      const ch = d.channels[0];
      expect(ch.param).toBe("pos_x");
      expect(ch.time_domain).toBe("clip_local");
      expect([ch.fps_num, ch.fps_den]).toEqual([24, 1]); // tl fps
      expect(ch.keys.map((k) => k.dt)).toEqual([0, 12, 36]);
      expect(ch.keys[1].curve).toEqual(
        { out: { mode: "manual", s: 1, w: 0.3 } });
    });

  it("captures the clip source fps for source_content channels", () => {
    const src = CH({ id: "ch-s", time_domain: "source_content",
                     keys: [{ id: "s0", frame: 20, value: 1,
                              interp: "linear" }] });
    const clip = { ...CLIP,
      animation: { version: 1, channels: [src] } } as TimelineClip;
    const d = buildClipboard(clip, TL, [ref("ch-s", "s0", "pos_x")]);
    expect(typeof d).not.toBe("string");
    const ch = (d as Exclude<typeof d, string>).channels[0];
    expect([ch.fps_num, ch.fps_den]).toEqual([30, 1]);
    expect(ch.keys[0].dt).toBe(0);
  });

  it("refuses reserved domains and empty selections", () => {
    const res = CH({ id: "ch-z", time_domain: "composition" as never,
                     keys: [{ id: "z0", frame: 0, value: 1,
                              interp: "linear" }] });
    const clip = { ...CLIP,
      animation: { version: 1, channels: [res] } } as TimelineClip;
    expect(buildClipboard(clip, TL, [ref("ch-z", "z0", "pos_x")]))
      .toMatch(/reserved domain/);
    expect(buildClipboard(CLIP, TL, [])).toMatch(/nothing selected/);
    expect(buildClipboard(CLIP, TL, [ref("ch-x", "gone", "pos_x")]))
      .toMatch(/no longer present/);
  });

  it("the in-memory store shares one clipboard, never persisted", () => {
    animClipboard.set(null);
    expect(animClipboard.get()).toBeNull();
    const d = buildClipboard(CLIP, TL, [ref("ch-x", "k0", "pos_x")]);
    animClipboard.set(d as Exclude<typeof d, string>);
    expect(animClipboard.get()?.key_count).toBe(1);
  });
});

describe("duplicateOp — offset paste of the selection", () => {
  it("places the copy at first-selected + offset (clip-local coord)",
    () => {
      const op = duplicateOp(CLIP, TL,
        [ref("ch-x", "k0", "pos_x"), ref("ch-x", "k1", "pos_x")], 24);
      expect(typeof op).not.toBe("string");
      const o = op as Exclude<typeof op, string>;
      expect(o.op).toBe("anim.transform");
      expect(o.family).toBe("paste");
      // first displayed frame = stored 0 + origin 4 → at = 4 + 24
      expect(o.at_frame).toBe(28);
      expect(o.frame_domain).toBe("clip_local");
      expect((o.data as { key_count: number }).key_count).toBe(2);
    });

  it("selectionSpan reports displayed clip-local extents", () => {
    expect(selectionSpan(CLIP, [
      ref("ch-x", "k0", "pos_x"), ref("ch-x", "k2", "pos_x")]))
      .toEqual({ first: 4, last: 40 });
  });
});
