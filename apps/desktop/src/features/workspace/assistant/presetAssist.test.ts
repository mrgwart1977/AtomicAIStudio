// AVEP-2-I4 — preset assist: context-consuming recommendations, the
// bounded preset intent grammar and pinned preset_apply planning —
// plus the honest schematic preview and the op payload shape. All
// surfaces plan only; nothing here executes.
import { describe, expect, it, vi } from "vitest";
import type { AnimPreset, TimelineClip } from "../../../api/types";
import {
  parsePresetIntent, planPresetApply, PRESET_TRIGGER,
  recommendPresets,
} from "./presetAssist";
import { schematic } from "../anim/presetBridge";
import { opPresetApply } from "../anim/animBridge";

vi.mock("../../../api/commands", () => ({
  previewCommand: vi.fn(), commitCommand: vi.fn(),
}));
vi.mock("../../../api/client", () => ({ apiFetch: vi.fn() }));

const CH = (param: string, keys: { dt: number; value?: number;
            value_param?: string; interp?: string }[]) =>
  ({ param, keys: keys.map((k) => ({ interp: "ease_in_out", ...k })) });

const preset = (over: Partial<AnimPreset>): AnimPreset => ({
  id: "builtin.x", revision: 3, schema_version: 1, scope: "builtin",
  name: "X", description: "…", category: "test", favorite: false,
  provenance: { source: "builtin" },
  template: {
    duration: { frames: 24, fps_num: 24, fps_den: 1 },
    channels: [CH("opacity", [
      { dt: 0, value: 0 }, { dt: 24, value: 1 }])],
    params: [],
    compatibility: { export_compatible: true } },
  ...over,
} as AnimPreset);

const PUSH_IN = preset({
  id: "builtin.cinematic-push-in", name: "Cinematic Push In",
  category: "cinematic",
  template: {
    duration: { frames: 32, fps_num: 24, fps_den: 1 },
    channels: [
      CH("scale_x", [{ dt: 0, value_param: "from_scale" },
                     { dt: 32, value: 1 }]),
      CH("scale_y", [{ dt: 0, value_param: "from_scale" },
                     { dt: 32, value: 1 }]),
      CH("opacity", [{ dt: 0, value: 0 }, { dt: 32, value: 1 }]),
    ],
    params: [{ name: "from_scale", type: "number", default: 0.8,
               minimum: 0.05, maximum: 4,
               semantic: "starting scale multiplier" }],
    compatibility: { export_compatible: true } },
} as Partial<AnimPreset>);

const FADE_IN = preset({ id: "builtin.fade-in", name: "Fade In",
  category: "fade" } as Partial<AnimPreset>);
const FADE_OUT = preset({ id: "builtin.fade-out", name: "Fade Out",
  category: "fade" } as Partial<AnimPreset>);
const BOUNCE = preset({ id: "builtin.subtle-bounce",
  name: "Subtle Bounce", category: "motion",
  template: {
    duration: { frames: 26, fps_num: 24, fps_den: 1 },
    channels: [CH("scale_x", [{ dt: 0, value_param: "from_scale" },
                              { dt: 26, value: 1 }])],
    params: [{ name: "from_scale", type: "number", default: 0.6 }],
    compatibility: { export_compatible: true } },
} as Partial<AnimPreset>);
const SMOOTH_IN = preset({ id: "builtin.smooth-entrance",
  name: "Smooth Entrance", category: "combined",
  template: {
    duration: { frames: 28, fps_num: 24, fps_den: 1 },
    channels: [CH("pos_y", [{ dt: 0, value_param: "distance" },
                            { dt: 28, value: 0 }])],
    params: [{ name: "distance", type: "number", default: 60,
               minimum: -4000, maximum: 4000 }],
    compatibility: { export_compatible: true } },
} as Partial<AnimPreset>);
const ADV = preset({ id: "builtin.subtle-bounce-adv",
  name: "Subtle Bounce (Bézier)", category: "motion",
  template: {
    duration: { frames: 26, fps_num: 24, fps_den: 1 },
    channels: [CH("scale_x", [{ dt: 0, value_param: "from_scale",
                                interp: "bezier" },
                              { dt: 26, value: 1 }])],
    params: [{ name: "from_scale", type: "number", default: 0.6 }],
    compatibility: { export_compatible: true,
                     notes: "advanced curve" } },
} as Partial<AnimPreset>);
const DOOR = preset({ id: "up.door-swing", scope: "project",
  name: "Door Swing", category: "custom",
  provenance: { source: "capture" } } as Partial<AnimPreset>);

const LIB = [PUSH_IN, FADE_IN, FADE_OUT, SMOOTH_IN, BOUNCE, ADV, DOOR];

const CLIP = {
  id: "c1", start_frames: 0, in_frame: 0, out_frame: 96,
  src_fps_num: 24, src_fps_den: 1,
  animation: { version: 1, channels: [] },
} as unknown as TimelineClip;
const TL = { fps_num: 24, fps_den: 1 };
const CTX = { clip: CLIP, detail: TL, extent: 96, clipLocal: 12 };
const PCTX = { fps: 24, extent: 96, clipLocal: 12 };

describe("PRESET_TRIGGER routing", () => {
  it("routes explicit preset prompts — never bare recipe words", () => {
    expect(PRESET_TRIGGER.test("use a cinematic push-in")).toBe(true);
    expect(PRESET_TRIGGER.test("apply the fade-in preset")).toBe(true);
    expect(PRESET_TRIGGER.test("make it bounce")).toBe(true);
    expect(PRESET_TRIGGER.test("fade in over 2 seconds")).toBe(false);
    expect(PRESET_TRIGGER.test("make the key linear")).toBe(false);
  });
});

describe("recommendPresets — context-consuming", () => {
  it("ranks fitting presets first on an unanimated clip", () => {
    const recs = recommendPresets(CTX, LIB, 4);
    expect(recs.length).toBe(4);
    // entrances get the unanimated-clip boost; deterministic order
    expect(recs[0].preset.id).toBe("builtin.fade-in");
    expect(recs[1].preset.id).toBe("builtin.smooth-entrance");
    expect(recs.every((r) => r.reasons.length > 0)).toBe(true);
    expect(recs.every((r) => r.suggested.atFrame === 12)).toBe(true);
  });

  it("discloses collisions honestly when params already animate", () => {
    const keyed = { ...CLIP, animation: { version: 1, channels: [
      { id: "ch", param: "opacity", time_domain: "clip_local",
        enabled: true, keys: [{ id: "k", frame: 0, value: 1,
                                interp: "linear" }] },
    ] } } as unknown as TimelineClip;
    const recs = recommendPresets(
      { ...CTX, clip: keyed }, LIB, 4);
    const pi = recs.find((r) => r.preset.id ===
      "builtin.cinematic-push-in");
    if (pi) {
      expect(pi.reasons.join(" ")).toMatch(/opacity already animate/);
    }
    const anyCollision = recs.some((r) =>
      r.reasons.join(" ").includes("already animate"));
    expect(anyCollision).toBe(true);
  });

  it("flags templates longer than the clip", () => {
    const recs = recommendPresets({ ...CTX, extent: 10 }, LIB, 4);
    expect(recs.some((r) =>
      r.reasons.join(" ").includes("exceeds the clip"))).toBe(true);
  });

  it("labels advanced-curve variants honestly, boosts favorites", () => {
    const favAdv = preset({ ...ADV, favorite: true });
    const recs = recommendPresets(CTX, [...LIB, favAdv], 6);
    const adv = recs.find((r) => r.preset.id ===
      "builtin.subtle-bounce-adv")!;
    expect(adv.reasons.join(" ")).toMatch(/advanced-curve/);
    expect(adv.reasons.join(" ")).not.toMatch(/fail-closed/);
    expect(adv.reasons).toContain("favorite");
  });
});

describe("parsePresetIntent — bounded grammar", () => {
  it("resolves the documented example verbatim", () => {
    const p = parsePresetIntent(
      "use a cinematic push-in over two seconds, increase scale by " +
      "15%, and preserve existing rotation", LIB, PCTX);
    expect(p.preset?.id).toBe("builtin.cinematic-push-in");
    expect(p.issues).toEqual([]);
    expect(p.overrides.duration).toBe(48);   // 2 s at 24 fps
    expect(p.overrides.params?.from_scale).toBeCloseTo(0.92); // ×1.15
    expect(p.overrides.excludeParams).toEqual(["rotation_deg"]);
    expect(p.understood.join(" ")).toMatch(/Cinematic Push In/);
  });

  it("resolves presets by slug words and user-preset names", () => {
    expect(parsePresetIntent("apply the fade-out preset", LIB, PCTX)
      .preset?.id).toBe("builtin.fade-out");
    expect(parsePresetIntent("use the door swing preset", LIB, PCTX)
      .preset?.id).toBe("up.door-swing");
    expect(parsePresetIntent("make it bounce", LIB, PCTX)
      .preset?.id).toBe("builtin.subtle-bounce");
  });

  it("parses direction, placement, intensity and replacement", () => {
    const p = parsePresetIntent(
      "push-in over 2 seconds in reverse at frame 10, replace " +
      "existing keys, intensity 150%", LIB, PCTX);
    expect(p.preset?.id).toBe("builtin.cinematic-push-in");
    expect(p.overrides.duration).toBe(48);
    expect(p.overrides.direction).toBe("reverse");
    expect(p.overrides.atFrame).toBe(10);
    expect(p.overrides.replace).toBe(true);
    expect(p.overrides.intensity).toBeCloseTo(1.5);
    expect(p.issues).toEqual([]);
  });

  it("refuses ambiguity and unsupported instructions explicitly", () => {
    const two = parsePresetIntent(
      "fade in preset and a cinematic push-in", LIB, PCTX);
    expect(two.preset).toBeNull();
    expect(two.issues.join(" ")).toMatch(/one preset at a time/);
    const none = parsePresetIntent("wiggle the preset", LIB, PCTX);
    expect(none.preset).toBeNull();
    expect(none.issues.join(" ")).toMatch(/no preset matched/);
    const twoDur = parsePresetIntent(
      "push-in over 2 seconds lasting 10 frames", LIB, PCTX);
    expect(twoDur.issues.join(" ")).toMatch(/two durations/);
    const badInt = parsePresetIntent(
      "push-in with intensity 900%", LIB, PCTX);
    expect(badInt.issues.join(" ")).toMatch(/intensity/);
    const noParam = parsePresetIntent(
      "push-in, increase hue by 10%", LIB, PCTX);
    expect(noParam.issues.join(" ")).toMatch(/no 'hue' parameter/);
  });
});

describe("planPresetApply — pinned governed ops", () => {
  it("pins preset identity + revision into each op", () => {
    const res = planPresetApply(PUSH_IN, [CLIP], CTX, {});
    expect(res.ok).toBe(true);
    expect(res.ops).toHaveLength(1);
    const op = res.ops[0] as Record<string, unknown>;
    expect(op.op).toBe("anim.preset_apply");
    expect(op.clip_id).toBe("c1");
    expect(op.preset_id).toBe("builtin.cinematic-push-in");
    expect(op.preset_revision).toBe(3);
    expect(op.at_frame).toBe(12);           // playhead default
    expect(op.duration).toBe(32);           // template default
    expect(res.explain.join(" ")).toMatch(/Cinematic Push In r3/);
  });

  it("fans one atomic batch across the selected clips", () => {
    const c2 = { ...CLIP, id: "c2" } as TimelineClip;
    const res = planPresetApply(SMOOTH_IN, [CLIP, c2], CTX,
      { duration: 40, excludeParams: ["pos_y"] });
    expect(res.ops).toHaveLength(2);
    expect(res.ops.map((o) => o.clip_id)).toEqual(["c1", "c2"]);
    const op = res.ops[0] as Record<string, unknown>;
    expect(op.duration).toBe(40);
    expect(op.exclude_params).toEqual(["pos_y"]);
  });

  it("refuses out-of-range declared parameters", () => {
    const res = planPresetApply(PUSH_IN, [CLIP], CTX,
      { params: { from_scale: 9 } });
    expect(res.ok).toBe(false);
    expect(res.issues.join(" ")).toMatch(/above its maximum 4/);
  });

  it("builds the governed op payload exactly", () => {
    expect(opPresetApply("c", {
      presetId: "p.x", atFrame: 5, duration: 30, intensity: 1.5,
      direction: "reverse", rounding: "round", replace: true,
      params: { from_scale: 0.9 }, excludeParams: ["opacity"],
      presetRevision: 7 }))
      .toEqual({ op: "anim.preset_apply", clip_id: "c",
        preset_id: "p.x", at_frame: 5, duration: 30, intensity: 1.5,
        direction: "reverse", rounding: "round", replace: true,
        params: { from_scale: 0.9 }, exclude_params: ["opacity"],
        preset_revision: 7 });
  });
});

describe("schematic — honest declaration preview", () => {
  it("samples each template channel at bound parameter values", () => {
    const chans = schematic(PUSH_IN, {}, 33);
    expect(chans.map((c) => c.param))
      .toEqual(["scale_x", "scale_y", "opacity"]);
    const op = chans[2];
    expect(op.points).toHaveLength(33);
    expect(op.points[0].u).toBe(0);
    expect(op.points[0].v).toBeCloseTo(0);
    expect(op.points[32].v).toBeCloseTo(1);
    const sx = chans[0];
    expect(sx.points[0].v).toBeCloseTo(0.8);  // from_scale default
    expect(sx.points[32].v).toBeCloseTo(1);
    // A bound override changes the sketch, not the definition.
    const bound = schematic(PUSH_IN, { from_scale: 2 }, 33);
    expect(bound[0].points[0].v).toBeCloseTo(2);
  });
});
