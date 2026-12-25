// AVEP-1-I5 — bounded intent interpreter: supported grammar only,
// conflicts and unsupported wording surface as explicit issues —
// never a silently invented interpretation.
import { describe, expect, it } from "vitest";
import { parseIntent } from "./intent";

describe("parseIntent — supported grammar", () => {
  it("parses a bare recipe", () => {
    const p = parseIntent("fade in", 24);
    expect(p.recipe).toBe("fade_in");
    expect(p.issues).toEqual([]);
  });

  it("parses the documented override examples", () => {
    // "three" isn't a digit — the duration span doesn't match; the
    // leftover word is honestly reported rather than guessed, and a
    // bare "fade" is flagged ambiguous (in or out?).
    const d = parseIntent("make the fade last three seconds", 24);
    expect(d.recipe).toBeNull();
    expect(d.issues.join(" ")).toMatch(/fade.*ambiguous|fade in.*fade out/i);
    expect(d.issues.join(" ")).toMatch(/three/);

    const p = parseIntent("fade in over 3 seconds", 24);
    expect(p.recipe).toBe("fade_in");
    expect(p.overrides.durationFrames).toBe(72);
    expect(p.issues).toEqual([]);

    const z = parseIntent("zoom in 15%", 24);
    expect(z.recipe).toBe("zoom_in");
    expect(z.overrides.magnitude).toBe(15);

    const s = parseIntent("slide in from the right", 24);
    expect(s.recipe).toBe("slide_in");
    expect(s.overrides.direction).toBe("right");

    const l = parseIntent("use linear interpolation", 24);
    expect(l.overrides.interp).toBe("linear");

    const r = parseIntent("make the rotation 5 degrees", 24);
    expect(r.recipe).toBe("rotate_subtle");
    expect(r.overrides.magnitude).toBe(5);
  });

  it("parses frame durations, px offsets, placement and replace", () => {
    const p = parseIntent("fade out over 12 frames", 24);
    expect(p.recipe).toBe("fade_out");
    expect(p.overrides.durationFrames).toBe(12);

    const s = parseIntent("slide in 200px", 24);
    expect(s.overrides.magnitude).toBe(200);

    const e = parseIntent("fade in at the start", 24);
    expect(e.overrides.placement).toBe("start");
    const w = parseIntent("zoom in across the whole clip", 24);
    expect(w.overrides.placement).toBe("whole");

    const x = parseIntent("fade in replace existing keys", 24);
    expect(x.overrides.replace).toBe(true);
  });

  it("understands equivalent phrasing that is deterministic", () => {
    expect(parseIntent("zoom out please", 24).recipe).toBe("zoom_out");
    expect(parseIntent("rotate the clip 10°", 24).recipe)
      .toBe("rotate_subtle");
    const g = parseIntent("make it grow 10 percent over 2s", 24);
    expect(g.recipe).toBe("zoom_in");
    expect(g.overrides.magnitude).toBe(10);
    expect(g.overrides.durationFrames).toBe(48);
  });

  it("flags bare ambiguous recipe words without guessing a direction", () => {
    const z = parseIntent("use a 15% zoom", 24);
    expect(z.recipe).toBeNull();
    expect(z.issues.join(" ")).toMatch(/zoom in.*zoom out/i);
    const f = parseIntent("give it a fade", 24);
    expect(f.recipe).toBeNull();
    expect(f.issues.join(" ")).toMatch(/fade in.*fade out/i);
  });
});

describe("parseIntent — honest rejection", () => {
  it("reports unknown wording instead of guessing", () => {
    const p = parseIntent("make it bounce", 24);
    expect(p.recipe).toBeNull();
    expect(p.issues.join(" ")).toMatch(/bounce/);
    expect(p.issues.join(" ")).toMatch(/supported wording/);
  });

  it("flags two recipes as ambiguous — no partial execution", () => {
    const p = parseIntent("fade in and slide in", 24);
    expect(p.issues.join(" ")).toMatch(/both|one recipe/);
  });

  it("flags conflicting durations and magnitudes", () => {
    const p = parseIntent("fade in over 2 seconds and 10 frames", 24);
    expect(p.issues.join(" ")).toMatch(/two durations/);
    const m = parseIntent("zoom in 10% and 5 degrees", 24);
    expect(m.issues.join(" ")).toMatch(/several magnitudes/);
  });

  it("rejects unusable durations", () => {
    const p = parseIntent("fade in over 0 frames", 24);
    expect(p.issues.join(" ")).toMatch(/at least 1 frame/);
    const q = parseIntent("fade in over -1 seconds", 24);
    expect(q.issues.join(" ")).toMatch(/not usable|duration/);
  });

  it("an empty or meaningless prompt explains itself", () => {
    const p = parseIntent("asdfgh", 24);
    expect(p.recipe).toBeNull();
    expect(p.issues.length).toBeGreaterThan(0);
  });

  it("overrides without a recipe say so", () => {
    const p = parseIntent("use linear", 24);
    expect(p.recipe).toBeNull();
    expect(p.overrides.interp).toBe("linear");
    expect(p.issues.join(" ")).toMatch(/no recipe/);
  });

  it("never fabricates: understood items are literal, not inferred", () => {
    const p = parseIntent("fade in over 3 seconds", 24);
    expect(p.understood.join(" ")).toMatch(/72f/);
    expect(Object.keys(p.overrides).sort()).toEqual(["durationFrames"]);
  });
});
