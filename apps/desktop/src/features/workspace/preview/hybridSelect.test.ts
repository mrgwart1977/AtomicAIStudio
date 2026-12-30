/** P-5 — hybrid selection qualification (frontend mirror).
 *
 * These vectors restate the CANONICAL Python rule
 * (`app/domain/hybrid_preview.py#select` + `#plan_prefetch`) — the
 * same (mode, interval-state) inputs must produce identical sources
 * and identical prefetch plans on both sides; a rule drift fails
 * both suites. */
import { describe, expect, it } from "vitest";
import type { CoverageInterval, HybridMode } from "../../../api/types";
import {
  SourceLatch, decisionFor, explainInterval, intervalAt,
  selectSource,
} from "./hybridSelect";
import { generatingFrames, planPrefetch } from "./hybridCoverage";

const MODES: HybridMode[] = ["auto", "original", "proxy", "rendered"];

function iv(kw: Partial<CoverageInterval>): CoverageInterval {
  return { start: 0, end: 24, requires_rendered: false, reasons: [],
    original: "eligible", proxy: "missing", rendered: "missing",
    visual_clips: 1, ...kw };
}

describe("selectSource — the deterministic mirror", () => {
  it("rendered-required intervals serve ONLY a verified segment", () => {
    const req = iv({ requires_rendered: true,
      reasons: ["enabled camera"], original: "ineligible",
      proxy: "n/a" });
    for (const st of ["missing", "generating", "failed", "stale"]) {
      for (const m of MODES) {
        expect(selectSource(m, { ...req, rendered: st }).source,
          `${m}/${st}`).toBe("unavailable");
      }
    }
    for (const m of MODES) {
      expect(selectSource(m,
        { ...req, rendered: "ready" }).source).toBe("rendered");
    }
  });

  it("auto prefers rendered > proxy > original", () => {
    expect(selectSource("auto",
      iv({ rendered: "ready", proxy: "ready" })).source)
      .toBe("rendered");
    expect(selectSource("auto",
      iv({ rendered: "missing", proxy: "ready" })).source)
      .toBe("proxy");
    expect(selectSource("auto",
      iv({ proxy: "partial" })).source).toBe("original");
    expect(selectSource("auto", iv({})).source).toBe("original");
  });

  it("explicit preferences with documented faithful fallbacks", () => {
    expect(selectSource("original",
      iv({ rendered: "ready", proxy: "ready" })).source)
      .toBe("original");
    expect(selectSource("proxy", iv({ proxy: "ready" })).source)
      .toBe("proxy");
    expect(selectSource("proxy", iv({})).source).toBe("original");
    expect(selectSource("rendered",
      iv({ rendered: "ready" })).source).toBe("rendered");
    expect(selectSource("rendered", iv({})).source).toBe("original");
  });

  it("every decision carries a non-empty honest reason", () => {
    for (const m of MODES) {
      for (const iv2 of [
        iv({}), iv({ rendered: "ready" }), iv({ proxy: "ready" }),
        iv({ requires_rendered: true, reasons: ["cam"],
          original: "ineligible", proxy: "n/a" }),
      ]) {
        expect(selectSource(m, iv2).reason.length).toBeGreaterThan(0);
      }
    }
  });
});

describe("intervalAt + decisionFor", () => {
  const ivs = [iv({ start: 0, end: 24 }), iv({ start: 24, end: 48 })];
  it("locates the containing half-open interval", () => {
    expect(intervalAt(ivs, 0)?.start).toBe(0);
    expect(intervalAt(ivs, 23)?.start).toBe(0);
    expect(intervalAt(ivs, 24)?.start).toBe(24);
    expect(intervalAt(ivs, 48)).toBeNull();
  });
  it("uncovered/null coverage is honest unavailable", () => {
    expect(decisionFor("auto", null, 0).source).toBe("unavailable");
    expect(decisionFor("auto", ivs, 99).source).toBe("unavailable");
  });
});

describe("SourceLatch — the documented stabilization rule", () => {
  const ready = iv({ start: 0, end: 24, rendered: "ready" });
  const plain = iv({ start: 0, end: 24 });
  const req = iv({ start: 24, end: 48, requires_rendered: true,
    reasons: ["cam"], original: "ineligible", proxy: "n/a" });

  it("holds a serviceable decision across its interval", () => {
    const l = new SourceLatch();
    // fresh decision at n=0 is 'rendered'; then the row vanishes from
    // a mid-interval refresh... the latch must drop at once.
    const d1 = l.resolve([ready], 0, "auto");
    expect(d1.source).toBe("rendered");
    // proxy arriving mid-interval must NOT displace held rendered
    const d2 = l.resolve(
      [{ ...ready, proxy: "ready" }], 1, "auto");
    expect(d2.source).toBe("rendered");
  });

  it("upgrades to a strictly-better verified source mid-interval", () => {
    const l = new SourceLatch();
    expect(l.resolve([plain], 0, "auto").source).toBe("original");
    const d = l.resolve([{ ...plain, rendered: "ready" }], 1, "auto");
    expect(d.source).toBe("rendered");
  });

  it("never displaces a held higher-rank source sideways/down", () => {
    const l = new SourceLatch();
    l.resolve([ready], 0, "auto");
    const d = l.resolve(
      [{ ...ready, rendered: "ready", proxy: "ready" }], 1, "auto");
    expect(d.source).toBe("rendered");
  });

  it("drops a source that lost serviceability", () => {
    const l = new SourceLatch();
    l.resolve([ready], 0, "auto");
    // row flipped to stale mid-interval → re-decide
    const d = l.resolve(
      [{ ...ready, rendered: "stale" }], 1, "auto");
    expect(d.source).toBe("original");
  });

  it("re-decides at every interval boundary", () => {
    const l = new SourceLatch();
    l.resolve([ready, req], 0, "auto");
    expect(l.resolve([ready, req], 24, "auto").source)
      .toBe("unavailable");
  });

  it("reset() forces a fresh evaluation", () => {
    const l = new SourceLatch();
    l.resolve([plain], 0, "auto");
    l.reset();
    const d = l.resolve([{ ...plain, rendered: "ready" }], 0, "auto");
    expect(d.source).toBe("rendered");
  });
});

describe("explainInterval", () => {
  it("names the source and the reason", () => {
    const s = explainInterval("auto",
      [iv({ start: 0, end: 24, rendered: "ready" })], 5);
    expect(s).toContain("rendered");
    expect(s).toContain("0–24");
  });
});

describe("planPrefetch — the bounded canonical mirror", () => {
  const LIM = { lookahead: 512, maxAuto: 2, maxSegmentFrames: 512,
    backMargin: 128 };
  const req = (start: number, end: number,
               kw: Partial<CoverageInterval> = {}) =>
    iv({ start, end, requires_rendered: true, reasons: ["cam"],
      original: "ineligible", proxy: "n/a", ...kw });

  it("auto targets only rendered-required uncovered intervals", () => {
    const ivs = [req(0, 100), iv({ start: 100, end: 200 }),
      req(200, 300, { rendered: "generating" }),
      req(300, 400, { rendered: "failed" }),
      req(400, 500, { rendered: "stale" })];
    // P-6 — the default adaptive paused plan keeps the bounded back
    // margin (the whole playhead interval when it fits the window);
    // 'fixed' reproduces the original forward-only slice exactly.
    expect(planPrefetch("auto", ivs, 50, LIM))
      .toEqual([{ start_frame: 0, end_frame: 100 }]);
    expect(planPrefetch("auto", ivs, 50, LIM, 0, 0, "fixed"))
      .toEqual([{ start_frame: 50, end_frame: 100 }]);
    expect(planPrefetch("original", ivs, 50, LIM)).toEqual([]);
    expect(planPrefetch("proxy", ivs, 50, LIM)).toEqual([]);
  });

  it("rendered mode targets every uncovered interval", () => {
    const ivs = [req(0, 100), iv({ start: 100, end: 200 })];
    expect(planPrefetch("rendered", ivs, 0, LIM)).toEqual([
      { start_frame: 0, end_frame: 100 },
      { start_frame: 100, end_frame: 200 }]);
  });

  it("is finite-bounded by lookahead + outstanding frames", () => {
    const ivs = [req(0, 5000)];
    expect(planPrefetch("auto", ivs, 0, LIM))
      .toEqual([{ start_frame: 0, end_frame: 512 }]);
    expect(planPrefetch("auto", ivs, 0, LIM, 512)).toEqual([]);
    expect(planPrefetch("auto", ivs, 0, LIM, 256))
      .toEqual([{ start_frame: 0, end_frame: 256 }]);
  });

  it("caps auto requests at maxAuto, playhead interval first", () => {
    const ivs = [req(0, 100), req(100, 200), req(200, 300)];
    const reqs = planPrefetch("auto", ivs, 50, LIM);
    expect(reqs).toEqual([
      { start_frame: 0, end_frame: 100 },
      { start_frame: 100, end_frame: 200 }]);
    expect(reqs.length).toBeLessThanOrEqual(2);
  });

  it("never reaches beyond the lookahead horizon", () => {
    const ivs = [req(0, 2000), req(8000, 8100)];
    // P-6 paused adaptive window [1000-128, 1000+512] — the slice
    // stays bounded by maxSegmentFrames AND the horizons both ways.
    expect(planPrefetch("auto", ivs, 1000, LIM))
      .toEqual([{ start_frame: 872, end_frame: 1384 }]);
    expect(planPrefetch("auto", ivs, 1000, LIM, 0, 0, "fixed"))
      .toEqual([{ start_frame: 1000, end_frame: 1512 }]);
  });

  it("generatingFrames counts only generating rows at the profile", () => {
    expect(generatingFrames([
      { start_frame: 0, end_frame: 100, status: "generating",
        profile: "p720" },
      { start_frame: 100, end_frame: 200, status: "ready",
        profile: "p720" },
      { start_frame: 200, end_frame: 300, status: "generating",
        profile: "p540" },
    ], "p720")).toBe(100);
  });
});
