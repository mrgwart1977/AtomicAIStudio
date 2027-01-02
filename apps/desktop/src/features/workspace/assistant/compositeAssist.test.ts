// AVEP-4-I5 — the bounded compositing grammar: the twelve mandated
// recipe intents, matte-source resolution, lock/refusal honesty, and
// the ordered governed step plans they produce.
import { describe, expect, it } from "vitest";
import {
  COMPOSITE_MASK_GUARD, COMPOSITE_RECIPE_IDS, COMPOSITE_TRIGGER,
  parseCompositeIntent, planComposite,
  type CompositePlanCtx,
} from "./compositeAssist";

const CTX = (over: Partial<CompositePlanCtx> = {}): CompositePlanCtx => ({
  clipId: "clip1",
  hasLayer: true,
  layerEnabled: true,
  locked: false,
  blendMode: "normal",
  matteMode: "none",
  belowId: "below",
  aboveId: "above",
  candidates: [
    { id: "below", label: "V2 · aa00bb" },
    { id: "other", label: "V1 · cc00dd" },
  ],
  timelineId: "tl",
  pin: { expected_timeline: { id: "tl", revision: 3 } },
  rampFrames: 24,
  ...over,
});

describe("COMPOSITE_TRIGGER", () => {
  it("fires on compositing vocabulary, not mask-authoring words", () => {
    expect(COMPOSITE_TRIGGER.test("blend this layer")).toBe(true);
    expect(COMPOSITE_TRIGGER.test("apply an alpha matte")).toBe(true);
    expect(COMPOSITE_TRIGGER.test("screen blend please")).toBe(true);
    expect(COMPOSITE_TRIGGER.test("add a luma reveal")).toBe(true);
    expect(COMPOSITE_TRIGGER.test("feather the edges")).toBe(false);
    expect(COMPOSITE_MASK_GUARD.test("feather the mask")).toBe(true);
    expect(COMPOSITE_MASK_GUARD.test("roto the subject")).toBe(true);
  });
});

describe("parseCompositeIntent", () => {
  it("recognizes all twelve recipes", () => {
    const cases: [string, string][] = [
      ["put the foreground over the background",
        "foreground_over_background"],
      ["isolate the subject", "subject_isolation"],
      ["tracked overlay", "tracked_overlay"],
      ["make it a screen light", "screen_light"],
      ["additive glow", "additive_glow"],
      ["shadow layer", "shadow_layer"],
      ["apply an alpha matte", "alpha_matte"],
      ["inverted alpha matte", "inverted_matte"],
      ["luma reveal", "luminance_reveal"],
      ["animated reveal", "animated_reveal"],
      ["frame the composition on camera", "camera_framed"],
      ["reset the composition", "reset_composition"],
    ];
    for (const [text, want] of cases) {
      const i = parseCompositeIntent(text);
      expect(i.recipe, text).toBe(want);
    }
    expect(COMPOSITE_RECIPE_IDS).toHaveLength(12);
  });

  it("precedence: inverted matte beats alpha matte; reset beats "
     + "generic composite", () => {
    expect(parseCompositeIntent("apply an inverted alpha matte")
      .recipe).toBe("inverted_matte");
    expect(parseCompositeIntent("reset the composite layer")
      .recipe).toBe("reset_composition");
  });

  it("captures matte-source hints verbatim", () => {
    const i = parseCompositeIntent(
      "alpha matte from the clip below");
    expect(i.overrides.sourceHint).toBe("below");
    const j = parseCompositeIntent("alpha matte using 'abc123'");
    expect(j.overrides.sourceHint).toBe("abc123");
  });

  it("refuses a second competing recipe honestly", () => {
    const i = parseCompositeIntent(
      "screen blend and also reset the composition");
    expect(i.issues.some((x) => x.includes("one compositing action")))
      .toBe(true);
  });

  it("flags mask-authoring vocabulary rather than rerouting", () => {
    const i = parseCompositeIntent(
      "matte out the subject and feather the mask");
    expect(i.issues.some((x) => x.includes("mask"))).toBe(true);
  });
});

describe("planComposite", () => {
  it("blend recipes: one governed composite.set step", () => {
    for (const [text, mode] of [
      ["screen it", "screen"],
      ["additive glow", "add"],
      ["shadow layer", "multiply"],
    ] as const) {
      const p = planComposite(parseCompositeIntent(text), CTX());
      expect(p.ok, text).toBe(true);
      expect(p.steps).toHaveLength(1);
      expect(p.steps[0].command).toBe("timeline.composite.set");
      expect(p.steps[0].payload!.blend_mode).toBe(mode);
      expect(p.steps[0].payload!.clip_id).toBe("clip1");
    }
  });

  it("creates the layer inline when none exists", () => {
    const p = planComposite(parseCompositeIntent("screen it"),
      CTX({ hasLayer: false }));
    expect(p.steps).toHaveLength(1);
    expect(p.steps[0].label).toContain("create layer");
    expect(p.steps[0].payload!.blend_mode).toBe("screen");
  });

  it("alpha matte: ensure-layer + bind steps, default source = "
     + "layer below", () => {
    const p = planComposite(parseCompositeIntent("alpha matte"),
      CTX({ hasLayer: false }));
    expect(p.ok).toBe(true);
    expect(p.steps.map((s) => s.command)).toEqual([
      "timeline.composite.set", "timeline.composite.matte"]);
    expect(p.steps[1].payload!.mode).toBe("alpha");
    expect(p.steps[1].payload!.source_clip_id).toBe("below");
    expect(p.sourceClipId).toBe("below");
  });

  it("inverted and luminance variants bind their modes", () => {
    const inv = planComposite(
      parseCompositeIntent("inverted alpha matte"), CTX());
    expect(inv.steps.at(-1)!.payload!.mode).toBe("alpha_inv");
    const luma = planComposite(
      parseCompositeIntent("luma matte"), CTX());
    expect(luma.steps.at(-1)!.payload!.mode).toBe("luma");
  });

  it("source hint resolves by suffix and by label", () => {
    const bySuffix = planComposite(
      parseCompositeIntent("alpha matte using 'aa00bb'"), CTX());
    expect(bySuffix.sourceClipId).toBe("below");
    const byLabel = planComposite(
      parseCompositeIntent("alpha matte from 'V1'"), CTX());
    expect(byLabel.sourceClipId).toBe("other");
    const above = planComposite(
      parseCompositeIntent("alpha matte from the clip above"),
      CTX());
    expect(above.sourceClipId).toBe("above");
    const bad = planComposite(
      parseCompositeIntent("alpha matte using 'zz99'"), CTX());
    expect(bad.ok).toBe(false);
    expect(bad.issues.some((x) => x.includes("zz99"))).toBe(true);
  });

  it("no matte source on the timeline → honest refusal", () => {
    const p = planComposite(parseCompositeIntent("alpha matte"),
      CTX({ belowId: null, candidates: [] }));
    expect(p.ok).toBe(false);
    expect(p.issues.some((x) => x.includes("no matte-source")))
      .toBe(true);
  });

  it("locked layer refuses mutations but reset stays available", () => {
    const p = planComposite(parseCompositeIntent("screen it"),
      CTX({ locked: true }));
    expect(p.ok).toBe(false);
    expect(p.issues[0]).toContain("locked");
    const r = planComposite(
      parseCompositeIntent("reset the composition"),
      CTX({ locked: true }));
    expect(r.ok).toBe(true);
    expect(r.steps[0].command).toBe("timeline.composite.reset");
  });

  it("animated reveal: luma matte + opacity ramp batch in order", () => {
    const p = planComposite(
      parseCompositeIntent("animated reveal"), CTX());
    expect(p.ok).toBe(true);
    const cmds = p.steps.map((s) => s.command);
    expect(cmds).toContain("timeline.composite.matte");
    expect(cmds).toContain("timeline.anim.batch");
    const batch = p.steps.find(
      (s) => s.command === "timeline.anim.batch")!;
    const ops = batch.payload!.operations as Record<string, unknown>[];
    expect(ops).toHaveLength(2);
    expect(ops[0]).toMatchObject(
      { op: "anim.set", param: "opacity", frame: 0, value: 0 });
    expect(ops[1]).toMatchObject(
      { op: "anim.set", param: "opacity", frame: 24, value: 1 });
  });

  it("tracked overlay + camera framed: governed step then "
     + "presentation nav step", () => {
    const tr = planComposite(
      parseCompositeIntent("tracked overlay"), CTX({ hasLayer: false }));
    expect(tr.ok).toBe(true);
    expect(tr.steps.at(-1)!.command).toBeNull();
    expect(tr.steps.at(-1)!.navTab).toBe("tracking");
    const cam = planComposite(
      parseCompositeIntent("frame it on camera"), CTX());
    expect(cam.steps.at(-1)!.navTab).toBe("tracking");
  });

  it("foreground over background explains the stacking authority", () => {
    const p = planComposite(
      parseCompositeIntent("foreground over background"), CTX());
    expect(p.ok).toBe(true);
    expect(p.explain[0]).toContain("stacking order");
  });

  it("subject isolation binds an alpha matte and discloses the "
     + "authoring boundary", () => {
    const p = planComposite(
      parseCompositeIntent("isolate the subject"), CTX());
    expect(p.ok).toBe(true);
    expect(p.steps.at(-1)!.payload!.mode).toBe("alpha");
    expect(p.explain.join(" ")).toContain("Tracking");
  });

  it("reset on a clip with no layer refuses honestly", () => {
    const p = planComposite(
      parseCompositeIntent("reset the composition"),
      CTX({ hasLayer: false }));
    expect(p.ok).toBe(false);
    expect(p.issues[0]).toContain("no composite layer");
  });
});
