// AVEP-1-I5 — recipe planner: context-adaptive defaults, supported
// overrides, honest conflict disclosure and blocking validation.
import { describe, expect, it } from "vitest";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { planRecipe, RECIPES, type RecipeCtx } from "./recipes";

const TL = { fps_num: 24, fps_den: 1 } as Pick<
  TimelineDetail, "fps_num" | "fps_den">;

const chan = (over: Partial<AnimChannelRow> = {}): AnimChannelRow => ({
  id: "ch1", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: [] as never, ...over,
} as AnimChannelRow);

const clip = (channels: AnimChannelRow[] = []): TimelineClip => ({
  id: "c1", timeline_id: "t1", start_frames: 0, in_frame: 0,
  src_frames: 48, src_fps_num: 24, src_fps_den: 1,
  animation: { version: 1, channels },
}) as TimelineClip;

const ctx = (c = clip(), extent = 48): RecipeCtx =>
  ({ clip: c, detail: TL, extent });

const opFrames = (p: ReturnType<typeof planRecipe>) =>
  [...new Set(p.ops.map((o) => Number(o.frame)))].sort((a, b) => a - b);

describe("planRecipe — defaults adapt to context", () => {
  it("fade_in: opacity 0 → evaluated target over ≈1s at the head", () => {
    const p = planRecipe("fade_in", ctx());
    expect(p.ok).toBe(true);
    expect(opFrames(p)).toEqual([0, 24]); // ~1s at 24fps
    expect(p.ops.map((o) => o.value)).toEqual([0, 1]);
    expect(p.ops.every((o) => o.param === "opacity" &&
      o.frame_domain === "clip_local")).toBe(true);
    expect(p.explain.join(" ")).toMatch(/opacity 0% → 100%/);
  });

  it("fade_out spans the FINAL ≈1s (tail placement)", () => {
    const p = planRecipe("fade_out", ctx());
    expect(opFrames(p)).toEqual([23, 47]);
    expect(p.ops.map((o) => o.value)).toEqual([1, 0]);
  });

  it("zoom_in: both axes grow 10% across the whole clip — atomic plan", () => {
    const p = planRecipe("zoom_in", ctx());
    const xs = p.ops.filter((o) => o.param === "scale_x");
    const ys = p.ops.filter((o) => o.param === "scale_y");
    expect(xs.map((o) => o.value)).toEqual([1, 1.1]);
    expect(ys.map((o) => o.value)).toEqual([1, 1.1]);
    expect(opFrames(p)).toEqual([0, 47]);
  });

  it("zoom_out shrinks with context endpoints (never below bounds)", () => {
    const p = planRecipe("zoom_out", ctx());
    const xs = p.ops.filter((o) => o.param === "scale_x")
      .map((o) => Number(o.value));
    expect(xs[0]).toBe(1);
    expect(xs[1]).toBeCloseTo(1 / 1.1, 6);
  });

  it("slide_in offsets to the evaluated final position — honest copy", () => {
    const c = clip([chan({ static_value: 40 })]);
    const p = planRecipe("slide_in", ctx(c));
    expect(p.ok).toBe(true);
    const xs = p.ops.filter((o) => o.param === "pos_x")
      .map((o) => Number(o.value));
    expect(xs).toEqual([40 - 160, 40]); // default left, 160px, target kept
    expect(p.explain.join(" ")).toMatch(/offset, not a guaranteed off-screen/);
  });

  it("rotate_subtle leans ~5° over the whole clip", () => {
    const p = planRecipe("rotate_subtle", ctx());
    expect(p.ops.map((o) => o.value)).toEqual([0, 5]);
  });

  it("honors non-neutral authoritative state instead of assuming it", () => {
    const c = clip([chan({ param: "opacity", static_value: 0.4,
      keys: [{ id: "k0", frame: 10, value: 0.4, interp: "linear" }] as never })]);
    const p = planRecipe("fade_in", ctx(c));
    // fade-in target = evaluated opacity at the end key, not 100%
    expect(p.ok).toBe(true);
    expect(p.conflicts.join(" ")).toMatch(/already holds 1 keyframe/);
  });

  it("refuses clips too short for distinct endpoints", () => {
    const p = planRecipe("fade_in", ctx(clip(), 1));
    expect(p.ok).toBe(false);
    expect(p.issues[0]).toMatch(/too short/);
    expect(p.ops).toEqual([]);
  });
});

describe("planRecipe — overrides", () => {
  it("durationFrames clamps honestly inside the clip", () => {
    const p = planRecipe("fade_in", ctx(), { durationFrames: 12 });
    expect(opFrames(p)).toEqual([0, 12]);
    const pLong = planRecipe("fade_in", ctx(), { durationFrames: 500 });
    expect(opFrames(pLong)).toEqual([0, 47]);
    expect(pLong.explain.join(" ")).toMatch(/clamped/);
  });

  it("magnitude applies per recipe (zoom %, slide px, °, fade target)", () => {
    const z = planRecipe("zoom_in", ctx(), { magnitude: 25 });
    expect(z.ops.find((o) => o.frame === 47)!.value).toBeCloseTo(1.25);
    const s = planRecipe("slide_in", ctx(), { magnitude: 50 });
    expect(s.ops.find((o) => o.frame === 0)!.value).toBe(-50);
    const r = planRecipe("rotate_subtle", ctx(), { magnitude: 8 });
    expect(r.ops[1].value).toBe(8);
    const f = planRecipe("fade_in", ctx(), { magnitude: 0.7 });
    expect(f.ops[1].value).toBe(0.7);
  });

  it("direction picks axis and sign", () => {
    const right = planRecipe("slide_in", ctx(), { direction: "right" });
    expect(right.ops.map((o) => o.value)).toEqual([160, 0]);
    const up = planRecipe("slide_in", ctx(), { direction: "up" });
    expect(up.ops.every((o) => o.param === "pos_y")).toBe(true);
    expect(up.ops[0].value).toBe(-160);
  });

  it("interp and placement overrides land on every staged key", () => {
    const p = planRecipe("fade_in", ctx(),
      { interp: "hold", placement: "end", durationFrames: 10 });
    expect(p.ops.every((o) => o.interp === "hold")).toBe(true);
    expect(opFrames(p)).toEqual([37, 47]);
  });

  it("collision rejection is preserved; replace discloses the displaced key", () => {
    // every walk candidate (0,1,-1,2,-2,3,-3 → 0,1,2,3) holds a key —
    // without replace the recipe must refuse, never displace silently.
    const c = clip([chan({ param: "opacity", keys: [
      { id: "kA", frame: 0, value: 0.9, interp: "linear" },
      { id: "kB", frame: 1, value: 0.8, interp: "linear" },
      { id: "kC", frame: 2, value: 0.7, interp: "linear" },
      { id: "kOld", frame: 3, value: 0.6, interp: "linear" },
    ] as never })]);
    const blocked = planRecipe("fade_in", ctx(c));
    expect(blocked.ok).toBe(false);
    expect(blocked.issues.join(" ")).toMatch(/no free frame|replace existing/);
    const ok = planRecipe("fade_in", ctx(c), { replace: true });
    expect(ok.ok).toBe(true);
    expect(ok.usesReplace).toBe(true);
    expect(ok.ops.some((o) => o.replace === true)).toBe(true);
    expect(ok.conflicts.join(" ")).toMatch(/displaces existing key kA/);
  });

  it("disables-channel state is disclosed, never silently enabled", () => {
    const c = clip([chan({ param: "opacity", enabled: false })]);
    const p = planRecipe("fade_in", ctx(c));
    expect(p.ok).toBe(true);
    expect(p.conflicts.join(" ")).toMatch(/disabled/);
    expect(p.ops.every((o) => o.op === "anim.set")).toBe(true);
  });

  it("source_content channels only get integral frames", () => {
    const sc = chan({ id: "chs", param: "opacity",
      time_domain: "source_content",
      keys: [] as never });
    const c = clip([sc]);
    (c as { src_fps_num: number }).src_fps_num = 30;
    const p = planRecipe("fade_in", ctx(c));
    // 30fps src in a 24fps timeline: only every 4th clip-local frame is
    // integral — placement walks to the next legal frame, never rounds.
    expect(p.ok).toBe(true);
    expect(p.conflicts.join(" ")).toMatch(/source-content/);
    for (const o of p.ops) {
      expect(Number(o.frame) * 30 / 24 % 1).toBe(0);
    }
  });

  it("planned values outside canonical bounds are refused", () => {
    const p = planRecipe("fade_in", ctx(), { magnitude: 2 });
    expect(p.ok).toBe(false);
    expect(p.issues[0]).toMatch(/above the maximum 1/);
    const z = planRecipe("zoom_in", ctx(), { magnitude: 2_000_000 });
    expect(z.ok).toBe(false);
    expect(z.issues[0]).toMatch(/above the maximum/);
  });
});

describe("recipe library completeness", () => {
  it("covers the six required recommendations", () => {
    expect(RECIPES.map((r) => r.id)).toEqual([
      "fade_in", "fade_out", "zoom_in", "zoom_out", "slide_in",
      "rotate_subtle"]);
  });
});
