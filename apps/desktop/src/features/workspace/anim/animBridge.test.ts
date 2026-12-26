// AVEP-1-I4 — governed animation bridge: staged-op payload shape,
// command-type mapping, the timeline pin, and the display↔channel
// frame conventions the workspace relies on.
import { describe, expect, it, vi } from "vitest";
import {
  ANIM_COMMAND_TYPES, batchPayload, COMMAND_FOR_OP,
  channelEvalFrame, clipLocalAt, commandPayload, describeEffect,
  EDITABLE_DOMAINS, evaluatedParams, isStaleError, keyDisplayFrame,
  opAnimDelete, opAnimEnable, opAnimInterp, opAnimMove, opAnimReset,
  opAnimSet, opTransformReset, opTransformSet, pinTimeline, previewOp,
} from "./animBridge";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";

const previewCommand = vi.fn();
vi.mock("../../../api/commands", () => ({
  previewCommand: (...a: unknown[]) => previewCommand(...a),
  commitCommand: vi.fn(),
}));

const TL = {
  id: "t1", project_id: "p1", name: "Cut", description: "",
  fps_num: 24, fps_den: 1, status: "active", revision: 9,
  created_at: "t", updated_at: "t",
} as TimelineDetail;

const CLIP = {
  id: "c1", project_id: "p1", timeline_id: "t1", track_id: "v1",
  start_frames: 48, position: 0, source_asset_id: "a", source_version_id: "v",
  source_sha256: "s", in_frame: 0, out_frame: 72, src_frames: 72,
  src_fps_num: 24, src_fps_den: 1, src_duration_s: 3,
  src_has_audio: true, gain_db: 0, fade_in_units: 0,
  fade_in_curve: "linear", fade_out_units: 0, fade_out_curve: "linear",
  automation_json: "[]", automation_interp: "linear",
  shot_id: null, scene_id: null, created_at: "t",
} as TimelineClip;

const CH = (over: Partial<AnimChannelRow> = {}): AnimChannelRow => ({
  id: "ch1", param: "pos_x", time_domain: "clip_local", enabled: true,
  static_value: null, origin_tl_frames: 0,
  keys: [
    { id: "k0", frame: 0, value: 0, interp: "linear" },
    { id: "k1", frame: 24, value: 24, interp: "linear" },
  ],
  ...over,
});

describe("governed command surface", () => {
  it("exposes all seventeen governed command types", () => {
    expect(ANIM_COMMAND_TYPES).toHaveLength(17);
    expect(ANIM_COMMAND_TYPES).toContain("timeline.anim.batch");
    // AVEP-2-I1 — the curve-editing command family
    expect(ANIM_COMMAND_TYPES).toContain("timeline.anim.curve");
    // AVEP-2-I3 — the advanced keyframe-operation family
    expect(ANIM_COMMAND_TYPES).toContain("timeline.anim.transform");
    // AVEP-2-I4 — preset application + the library commands
    expect(ANIM_COMMAND_TYPES).toContain("timeline.anim.preset_apply");
    expect(ANIM_COMMAND_TYPES).toContain("anim.preset.create");
    expect(Object.keys(COMMAND_FOR_OP)).toHaveLength(11);
    expect(COMMAND_FOR_OP["anim.set"]).toBe("timeline.anim.set");
    expect(COMMAND_FOR_OP["anim.curve"]).toBe("timeline.anim.curve");
    expect(COMMAND_FOR_OP["anim.transform"])
      .toBe("timeline.anim.transform");
    expect(COMMAND_FOR_OP["anim.preset_apply"])
      .toBe("timeline.anim.preset_apply");
    expect(COMMAND_FOR_OP["transform.reset"])
      .toBe("timeline.transform.reset");
  });

  it("builds normalized staged ops", () => {
    expect(opTransformSet("c", { pos_x: 1 }))
      .toEqual({ op: "transform.set", clip_id: "c", values: { pos_x: 1 } });
    expect(opTransformReset("c", ["pos_x"]))
      .toEqual({ op: "transform.reset", clip_id: "c", params: ["pos_x"] });
    expect(opAnimSet("c", { param: "pos_x", frame: 4, value: 2 }))
      .toEqual({ op: "anim.set", clip_id: "c", param: "pos_x",
                 frame: 4, value: 2 });
    expect(opAnimDelete("c", { channelId: "ch", keyId: "k" }))
      .toEqual({ op: "anim.delete", clip_id: "c",
                 channel_id: "ch", key_id: "k" });
    expect(opAnimMove("c", { channelId: "ch", keyId: "k", frame: 9,
                             frameDomain: "clip_local", replace: true }))
      .toEqual({ op: "anim.move", clip_id: "c", channel_id: "ch",
                 key_id: "k", frame: 9, frame_domain: "clip_local",
                 replace: true });
    expect(opAnimEnable("c", { channelId: "ch", enabled: false }))
      .toEqual({ op: "anim.enable", clip_id: "c", channel_id: "ch",
                 enabled: false });
    expect(opAnimReset("c", { channelId: "ch", removeChannel: true }))
      .toEqual({ op: "anim.reset", clip_id: "c", channel_id: "ch",
                 remove_channel: true });
    expect(opAnimInterp("c", { channelId: "ch", interp: "hold" }))
      .toEqual({ op: "anim.interp", clip_id: "c", channel_id: "ch",
                 interp: "hold" });
  });

  it("omits undefined op fields rather than sending nulls", () => {
    const op = opAnimSet("c", { param: "pos_x", frame: 4, value: 2 });
    expect("key_id" in op).toBe(false);
    expect("replace" in op).toBe(false);
  });
});

describe("payload + pin", () => {
  it("pins the timeline revision on every command", () => {
    expect(pinTimeline(TL)).toEqual({
      expected_timeline: { id: "t1", revision: 9 } });
    expect(commandPayload(opAnimEnable("c1", { enabled: true }), TL))
      .toEqual({ timeline_id: "t1", clip_id: "c1", enabled: true,
                 expected_timeline: { id: "t1", revision: 9 } });
  });

  it("flattens single ops into the command payload", () => {
    const p = commandPayload(
      opAnimSet("c1", { param: "pos_x", frame: 4, value: 2 }), TL);
    expect(p).not.toHaveProperty("op");
    expect(p.frame).toBe(4);
  });

  it("builds the batch envelope", () => {
    const ops = [opAnimEnable("c1", { channelId: "a", enabled: true }),
                 opTransformSet("c1", { pos_x: 2 })];
    expect(batchPayload(ops, TL)).toEqual({
      timeline_id: "t1", operations: ops,
      expected_timeline: { id: "t1", revision: 9 } });
  });

  it("previews through the UCC proposal path", async () => {
    previewCommand.mockResolvedValue({ summary: "x" });
    await previewOp("p1", opAnimEnable("c1", { enabled: true }), TL);
    expect(previewCommand).toHaveBeenCalledWith(
      "p1", "timeline.anim.enable",
      { timeline_id: "t1", clip_id: "c1", enabled: true,
        expected_timeline: { id: "t1", revision: 9 } });
  });
});

describe("frame mapping", () => {
  it("clip-local = playhead − clip start", () => {
    expect(clipLocalAt(CLIP, 60)).toBe(12);
    expect(clipLocalAt(CLIP, 20)).toBe(-28);
  });

  it("clip_local keys display at stored + origin (split fragments)", () => {
    // Split right-fragment channel: origin −36 — stored 40 displays
    // at clip-local 4 (backend test_avep1_i3 semantics).
    const ch = CH({ origin_tl_frames: -36 });
    expect(keyDisplayFrame(ch, 40, CLIP, TL)).toBe(4);
    expect(channelEvalFrame(ch, 4, CLIP, TL)).toBe(40);
  });

  it("source_content keys display via in_frame + fps ratio", () => {
    const ch = CH({ param: "rotation_deg",
                    time_domain: "source_content" });
    // 1:1 fps — absolute source 36 sits at clip-local 36.
    expect(keyDisplayFrame(ch, 36, CLIP, TL)).toBe(36);
    expect(channelEvalFrame(ch, 36, CLIP, TL)).toBe(36);
  });

  it("non-integral source mapping refuses honestly (null)", () => {
    const clip30 = { ...CLIP, src_fps_num: 30 } as TimelineClip;
    const ch = CH({ time_domain: "source_content" });
    // clip-local 1 → source 0 + 1·30/24 = 1.25 — not a render boundary.
    expect(channelEvalFrame(ch, 1, clip30, TL)).toBeNull();
    expect(channelEvalFrame(ch, 4, clip30, TL)).toBe(5); // 4·30/24 = 5
  });

  it("reserved domains have no display mapping", () => {
    const ch = CH({ time_domain: "composition" });
    expect(keyDisplayFrame(ch, 5, CLIP, TL)).toBeNull();
    expect(channelEvalFrame(ch, 5, CLIP, TL)).toBeNull();
    expect(EDITABLE_DOMAINS.has(ch.time_domain)).toBe(false);
  });
});

describe("evaluatedParams — conformant readout", () => {
  it("evaluates channels at the mapped frame; disabled → static", () => {
    const anim = { version: 1, channels: [
      CH(), // pos_x ramp 0→24 over 24 keys
      CH({ id: "ch2", param: "opacity", enabled: false,
           static_value: 0.5, keys: [] }),
      CH({ id: "ch3", param: "scale_x", static_value: null, keys: [] }),
    ] };
    const { values, unresolved } = evaluatedParams(anim, CLIP, 12, TL);
    expect(values.pos_x).toBeCloseTo(12);   // lerp midpoint
    expect(values.opacity).toBe(0.5);       // disabled → static
    expect(values.scale_x).toBe(1);         // no keys → default
    expect(values.rotation_deg).toBe(0);    // no channel → neutral
    expect(unresolved).toEqual([]);
  });

  it("marks non-integral source mappings unresolved, shows static", () => {
    const clip30 = { ...CLIP, src_fps_num: 30 } as TimelineClip;
    const anim = { version: 1, channels: [
      CH({ param: "rotation_deg", time_domain: "source_content",
           keys: [{ id: "r0", frame: 0, value: 0, interp: "linear" },
                  { id: "r1", frame: 72, value: 72, interp: "linear" }] }),
    ] };
    const { values, unresolved } = evaluatedParams(anim, clip30, 1, TL);
    expect(unresolved).toEqual(["rotation_deg"]);
    expect(values.rotation_deg).toBe(0); // static fallback shown
  });
});

describe("error + effect surfaces", () => {
  it("detects stale-revision refusals for the refresh affordance", () => {
    expect(isStaleError(new Error(
      "422: timeline changed since preview — re-preview"))).toBe(true);
    expect(isStaleError(new Error("409: revision conflict"))).toBe(true);
    expect(isStaleError(new Error("422: unknown parameter 'x'"))).toBe(false);
    expect(isStaleError("nope")).toBe(false);
  });

  it("describes resolved effects in the planner's terms", () => {
    expect(describeEffect({
      op: "anim.set", clip_id: "c1", action: "create_key",
      param: "pos_x", key_id: null, provisional_key: true,
      resolved_frame: 40, resolved_frame_domain: "clip_local",
    })).toBe("anim.set create key on pos_x (new key) @ stored frame 40 clip_local");
    expect(describeEffect({
      op: "anim.reset", clip_id: "c1", action: "remove_channel",
      param: "pos_x", destructive: true, removed_keyframes: 3,
    })).toContain("destructive");
  });
});
