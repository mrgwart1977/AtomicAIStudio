/** AVEP-P4 — preview-assist grammar qualification: triggers route
 * preview prompts to ONE governed command; ambiguity and unsupported
 * wording surface as issues, never a plan. */
import { describe, expect, it } from "vitest";
import {
  parsePreviewIntent, planPreview, PREVIEW_MAX_SEGMENT_FRAMES,
  PREVIEW_TRIGGER,
} from "./previewAssist";

const CTX = { playheadFrame: 100, programEnd: 960, fps: 24 };
const PCTX = { playheadFrame: 100, programEnd: 960,
  maxSegmentFrames: PREVIEW_MAX_SEGMENT_FRAMES };

describe("PREVIEW_TRIGGER", () => {
  it("matches render/clear preview wording", () => {
    for (const s of [
      "render preview", "render the preview", "rendered preview",
      "clear preview cache", "drop preview segments",
      "preview render", "preview segment", "regenerate preview",
    ]) {
      expect(PREVIEW_TRIGGER.test(s), s).toBe(true);
    }
  });
  it("does not steal animation or camera prompts", () => {
    for (const s of [
      "preview the camera move", "zoom in 15%", "push in",
      "use a cinematic preset", "fade in over 2 seconds",
    ]) {
      expect(PREVIEW_TRIGGER.test(s), s).toBe(false);
    }
  });
});

describe("parsePreviewIntent", () => {
  it("render with no modifiers → playhead interval, defaults", () => {
    const i = parsePreviewIntent("render preview", CTX);
    expect(i.action).toBe("render");
    expect(i.profile).toBeNull();
    expect(i.issues).toEqual([]);
  });
  it("quality words resolve to profiles", () => {
    expect(parsePreviewIntent("render preview fast", CTX).profile)
      .toBe("p540");
    expect(parsePreviewIntent("render preview high", CTX).profile)
      .toBe("p1080");
    expect(parsePreviewIntent("render preview 720p", CTX).profile)
      .toBe("p720");
  });
  it("explicit frame range wins", () => {
    const i = parsePreviewIntent(
      "render preview from frame 20 to frame 80", CTX);
    expect(i.startFrame).toBe(20);
    expect(i.endFrame).toBe(80);
    expect(i.intervalKind).toBe("range");
  });
  it("'next N seconds' resolves through fps", () => {
    const i = parsePreviewIntent("render the next 2 seconds", CTX);
    expect(i.startFrame).toBe(100);
    expect(i.endFrame).toBe(148);
  });
  it("'whole timeline' spans the program", () => {
    const i = parsePreviewIntent("render preview whole timeline", CTX);
    expect(i.startFrame).toBe(0);
    expect(i.endFrame).toBe(960);
  });
  it("clear intent has no interval or quality", () => {
    const i = parsePreviewIntent("clear preview cache", CTX);
    expect(i.action).toBe("clear");
  });
  it("render + clear together is ambiguous", () => {
    const i = parsePreviewIntent(
      "render preview then clear preview cache", CTX);
    expect(i.action).toBeNull();
    expect(i.issues.join()).toMatch(/one\s+preview action/i);
  });
  it("conflicting qualities surface an issue", () => {
    const i = parsePreviewIntent(
      "render preview fast high quality", CTX);
    expect(i.issues.join()).toMatch(/conflicting qualities/i);
  });
  it("unsupported words are reported verbatim", () => {
    const i = parsePreviewIntent("render preview sparkly", CTX);
    expect(i.issues.join()).toMatch(/'sparkly'/);
  });
});

describe("planPreview", () => {
  it("defaults: playhead + bound window, balanced profile", () => {
    const p = planPreview(
      parsePreviewIntent("render preview", CTX), PCTX);
    expect(p.ok).toBe(true);
    expect(p.command).toBe("timeline.preview.render");
    expect(p.startFrame).toBe(100);
    expect(p.endFrame).toBe(100 + PREVIEW_MAX_SEGMENT_FRAMES);
    expect(p.profile).toBe("p720");
    expect(p.explain.join()).toMatch(/no quality specified/i);
  });
  it("an over-bound interval is bounded, disclosed", () => {
    const p = planPreview(parsePreviewIntent(
      "render preview whole timeline", CTX), PCTX);
    expect(p.ok).toBe(true);
    expect(p.endFrame! - p.startFrame!)
      .toBe(PREVIEW_MAX_SEGMENT_FRAMES);
    expect(p.explain.join()).toMatch(/frame bound/i);
  });
  it("the interval clips to the program end", () => {
    const p = planPreview(parsePreviewIntent("render preview",
      { ...CTX, playheadFrame: 900 }),
      { ...PCTX, playheadFrame: 900 });
    expect(p.endFrame).toBe(960);
    expect(p.explain.join()).toMatch(/clipped to the program end/i);
  });
  it("clear plans to timeline.preview.clear", () => {
    const p = planPreview(
      parsePreviewIntent("clear preview cache", CTX), PCTX);
    expect(p.ok).toBe(true);
    expect(p.command).toBe("timeline.preview.clear");
    expect(p.startFrame).toBeNull();
  });
  it("a playhead at the program end has nothing to render", () => {
    const p = planPreview(parsePreviewIntent("render preview",
      { ...CTX, playheadFrame: 960 }),
      { ...PCTX, playheadFrame: 960 });
    expect(p.ok).toBe(false);
    expect(p.command).toBeNull();
  });
  it("issues block the plan", () => {
    const p = planPreview(parsePreviewIntent(
      "render preview sparkly", CTX), PCTX);
    expect(p.ok).toBe(false);
  });
});

describe("P-5 — unified hybrid mode + coverage intents", () => {
  it("mode phrasing resolves to the four modes", () => {
    for (const [s, mode] of [
      ["preview mode automatic", "auto"],
      ["preview mode auto", "auto"],
      ["preview mode original", "original"],
      ["preview mode proxy", "proxy"],
      ["switch preview to rendered", "rendered"],
      ["set preview to original", "original"],
      ["use proxies", "proxy"],
      ["prefer proxies", "proxy"],
      ["automatic preview", "auto"],
      ["cinematic preview", "rendered"],
    ] as const) {
      const i = parsePreviewIntent(s, CTX);
      expect(i.mode, s).toBe(mode);
      expect(i.issues, s).toEqual([]);
    }
  });
  it("an unknown mode word is an issue", () => {
    const i = parsePreviewIntent("preview mode sparkly", CTX);
    expect(i.mode).toBeNull();
    expect(i.issues.join()).toMatch(/not a preview mode/i);
  });
  it("conflicting mode words are ambiguous", () => {
    const i = parsePreviewIntent(
      "preview mode rendered and use proxies", CTX);
    expect(i.issues.join()).toMatch(/conflicting mode/i);
  });
  it("a mode-only plan carries no governed command", () => {
    const p = planPreview(
      parsePreviewIntent("preview mode rendered", CTX), PCTX);
    expect(p.ok).toBe(true);
    expect(p.mode).toBe("rendered");
    expect(p.command).toBeNull();
  });
  it("mode + render compose into one approved plan", () => {
    const p = planPreview(parsePreviewIntent(
      "render preview — preview mode rendered", CTX), PCTX);
    expect(p.ok).toBe(true);
    expect(p.mode).toBe("rendered");
    expect(p.command).toBe("timeline.preview.render");
  });
  it("coverage questions answer honestly with no command", () => {
    for (const s of [
      "preview coverage",
      "why is the preview red",
      "what source is the preview using",
    ]) {
      const p = planPreview(parsePreviewIntent(s, CTX), PCTX);
      expect(p.ok, s).toBe(true);
      expect(p.coverage, s).toBe(true);
      expect(p.command, s).toBeNull();
    }
  });
  it("quality words still bind the unified profile", () => {
    const p = planPreview(parsePreviewIntent(
      "render preview high — preview mode rendered", CTX), PCTX);
    expect(p.ok).toBe(true);
    expect(p.profile).toBe("p1080");
    expect(p.mode).toBe("rendered");
  });
});

describe("P-6 — sustained preparation intents", () => {
  it("every directive-representative request routes the trigger", () => {
    for (const s of [
      "prepare the next 30 seconds for smooth cinematic playback",
      "prepare the selected scene at balanced quality",
      "prioritize my current editing area",
      "prepare upcoming playback",
      "use fast preview for this sequence",
      "use high-quality preview for the selected shot",
      "explain why playback is buffering",
      "regenerate the affected preview coverage",
      "cancel obsolete preview preparation",
      "explain current cache or resource limitations",
    ]) {
      expect(PREVIEW_TRIGGER.test(s), s).toBe(true);
    }
  });
  it("'prepare the next 30 seconds' plans a bounded render span", () => {
    const p = planPreview(parsePreviewIntent(
      "prepare the next 30 seconds for smooth cinematic playback",
      CTX), PCTX);
    expect(p.ok).toBe(true);
    expect(p.command).toBe("timeline.preview.render");
    expect(p.startFrame).toBe(100);
    // 30s at 24fps (720) exceeds the 512-frame segment bound — the
    // plan stays inside admission and discloses the bound.
    expect(p.endFrame).toBe(100 + PREVIEW_MAX_SEGMENT_FRAMES);
    expect(p.explain.join()).toMatch(/frame bound/i);
  });
  it("editing-area/selected-scene/upcoming resolve to the playhead", () => {
    for (const s of [
      "prioritize my current editing area",
      "prepare the selected scene at balanced quality",
      "prepare upcoming playback",
    ]) {
      const i = parsePreviewIntent(s, CTX);
      expect(i.action, s).toBe("render");
      expect(i.intervalKind, s).toBe("playhead");
      expect(i.issues, s).toEqual([]);
    }
  });
  it("'use fast/high preview' binds quality + the playhead area", () => {
    const fast = planPreview(parsePreviewIntent(
      "use fast preview for this sequence", CTX), PCTX);
    expect(fast.ok).toBe(true);
    expect(fast.command).toBe("timeline.preview.render");
    expect(fast.profile).toBe("p540");
    const high = planPreview(parsePreviewIntent(
      "use high-quality preview for the selected shot", CTX), PCTX);
    expect(high.ok).toBe(true);
    expect(high.profile).toBe("p1080");
  });
  it("'regenerate the affected preview coverage' → render plan", () => {
    const p = planPreview(parsePreviewIntent(
      "regenerate the affected preview coverage", CTX), PCTX);
    expect(p.ok).toBe(true);
    expect(p.command).toBe("timeline.preview.render");
  });
  it("buffering/resource questions are honest coverage answers", () => {
    for (const s of [
      "explain why playback is buffering",
      "explain current cache or resource limitations",
    ]) {
      const p = planPreview(parsePreviewIntent(s, CTX), PCTX);
      expect(p.ok, s).toBe(true);
      expect(p.coverage, s).toBe(true);
      expect(p.command, s).toBeNull();
    }
  });
  it("cancel plans the bounded preparation-cancellation path", () => {
    for (const s of [
      "cancel preview preparation",
      "cancel obsolete preview preparation",
    ]) {
      const p = planPreview(parsePreviewIntent(s, CTX), PCTX);
      expect(p.ok, s).toBe(true);
      expect(p.cancelPreparation, s).toBe(true);
      expect(p.command, s).toBeNull();   // presentation-level, no governed command
      expect(p.explain.join(), s).toMatch(/manual renders.*untouched/i);
    }
  });
  it("cancel + render in one prompt is honestly ambiguous", () => {
    const i = parsePreviewIntent(
      "cancel preview preparation then render preview", CTX);
    expect(i.action).toBeNull();
    expect(i.issues.join()).toMatch(/one preview action/i);
    const p = planPreview(i, PCTX);
    expect(p.ok).toBe(false);
  });
  it("non-preview 'prepare'/'explain' prompts do not route", () => {
    for (const s of [
      "prepare dinner", "explain quantum mechanics",
      "preview the camera move",
    ]) {
      expect(PREVIEW_TRIGGER.test(s), s).toBe(false);
    }
  });
});
