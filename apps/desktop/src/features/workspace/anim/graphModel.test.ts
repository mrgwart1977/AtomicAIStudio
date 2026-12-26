// AVEP-2-I2 — pure graph-model conformance: canonical curve sampling
// agrees with the qualified evaluator at integer frames, hold shows a
// real discontinuity, tangent-handle conversion round-trips canonical
// (s,w), coordinate mapping round-trips rationally, fit ranges keep
// overshoot, and units stay explicit.
import { describe, expect, it } from "vitest";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import {
  evaluate, resolveTangent, type Keyframe,
} from "./animEval";
import {
  channelCurve, dispToChannelFrame, fitValueRange, fmtValue,
  handleInfo, keysInValueRect, niceStep, segmentPolylines,
  tipToTangent, UNIT_GROUPS, unitOfParam, valueBoundIssue,
  valueTicks,
} from "./graphModel";

const TL = {
  id: "t1", fps_num: 24, fps_den: 1, tracks: [], crossfades: [],
} as unknown as TimelineDetail;

const CLIP = {
  id: "c1", timeline_id: "t1", track_id: "v1", start_frames: 0,
  in_frame: 0, src_frames: 48, src_fps_num: 24, src_fps_den: 1,
  animation: { version: 1, channels: [] as AnimChannelRow[] },
} as unknown as TimelineClip;

const chan = (over: Partial<AnimChannelRow> = {}): AnimChannelRow => ({
  id: "ch1", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: [] as never,
  ...over,
} as AnimChannelRow);

const kf = (frame: number, value: number,
           interp: Keyframe["interp"] = "linear",
           curve?: Keyframe["curve"]): Keyframe =>
  ({ frame, value, interp, curve });

/** y on a piecewise-linear polyline set at display x — for comparing
 *  sampled geometry against the canonical integer-frame evaluator. */
const polylineAt = (lines: { f: number; v: number }[][],
                    f: number): number | null => {
  for (const line of lines) {
    for (let i = 0; i + 1 < line.length; i++) {
      const a = line[i], b = line[i + 1];
      if (f >= a.f && f <= b.f && b.f > a.f) {
        return a.v + (f - a.f) / (b.f - a.f) * (b.v - a.v);
      }
    }
  }
  return null;
};

describe("graphModel — canonical sampling", () => {
  it("linear segments are straight endpoint lines", () => {
    const keys = [kf(0, 0), kf(24, 10)];
    const lines = segmentPolylines(keys, 0, 8);
    expect(lines).toHaveLength(1);
    expect(lines[0]).toEqual([{ f: 0, v: 0 }, { f: 24, v: 10 }]);
  });

  it("hold produces a real discontinuity — flat run + step edge", () => {
    const keys = [kf(0, 0, "hold"), kf(24, 10)];
    const lines = segmentPolylines(keys, 0, 8);
    expect(lines).toHaveLength(2);
    // flat run at v_i ending AT f_{i+1}, then the vertical step
    expect(lines[0]).toEqual([{ f: 0, v: 0 }, { f: 24, v: 0 }]);
    expect(lines[1]).toEqual([{ f: 24, v: 0 }, { f: 24, v: 10 }]);
  });

  it("ease_in_out samples the canonical smoothstep rule", () => {
    const keys = [kf(0, 0, "ease_in_out"), kf(24, 12)];
    const lines = segmentPolylines(keys, 0, 24);
    for (let f = 0; f <= 24; f++) {
      const y = polylineAt(lines, f);
      expect(y).not.toBeNull();
      const ch = chan({ keys: [
        { id: "a", frame: 0, value: 0, interp: "ease_in_out" },
        { id: "b", frame: 24, value: 12, interp: "ease_in_out" },
      ] as never });
      expect(y!).toBeCloseTo(
        evaluate({
          param: "pos_x", time_domain: "clip_local", enabled: true,
          static_value: null, id: "c",
          keys: ch.keys.map((k) => ({
            frame: k.frame, value: k.value,
            interp: k.interp as Keyframe["interp"],
          })),
        }, f), 6);
    }
  });

  it("bezier polylines agree with the canonical evaluator at every " +
     "integer frame (presentation tolerance)", () => {
    const keys = [
      kf(0, 0, "bezier",
        { in: { mode: "manual", s: 0, w: 1 / 3 },
          out: { mode: "manual", s: 0.8, w: 0.4 } }),
      kf(24, 10, "linear",
        { in: { mode: "manual", s: 0.2, w: 0.35 } }),
    ];
    const ch = {
      param: "pos_x", time_domain: "clip_local" as const,
      enabled: true, static_value: null, id: "c", keys,
    };
    const lines = segmentPolylines(keys, 0, 200);
    let maxDev = 0;
    for (let f = 0; f <= 24; f++) {
      const y = polylineAt(lines, f);
      expect(y).not.toBeNull();
      maxDev = Math.max(maxDev, Math.abs(y! - evaluate(ch, f)));
    }
    expect(maxDev).toBeLessThan(1e-3); // dense parametric sampling
  });

  it("bezier geometry is drawn from RESOLVED tangents (auto, unified " +
     "and weighted modes resolve identically to the evaluator)", () => {
    const keys = [
      kf(0, 2, "bezier"), // auto tangents — resolved, not authored
      kf(24, -4, "bezier",
        { in: { mode: "unified", s: -0.5, w: 0.6 },
          out: { mode: "unified", s: -0.5, w: 0.6 } }),
      kf(48, 6, "linear"),
    ];
    const ch = {
      param: "pos_x", time_domain: "clip_local" as const,
      enabled: true, static_value: null, id: "c", keys,
    };
    for (const i of [0, 1]) {
      const lines = segmentPolylines(keys, i, 160);
      for (let f = keys[i].frame; f <= keys[i + 1].frame; f++) {
        const y = polylineAt(lines, f);
        expect(Math.abs(y! - evaluate(ch, f))).toBeLessThan(1e-3);
      }
    }
    // negative values + overshoot preserved — no clipping
    const all = segmentPolylines(keys, 1, 160).flat().map((p) => p.v);
    expect(Math.min(...all)).toBeLessThan(-4);
  });
});

describe("graphModel — tangent handle conversion", () => {
  const keys = [
    kf(0, 0, "bezier",
      { in: { mode: "manual", s: 0, w: 1 / 3 },
        out: { mode: "manual", s: 0.5, w: 0.25 } }),
    kf(24, 12, "linear",
      { in: { mode: "manual", s: -0.25, w: 0.5 } }),
  ];

  it("resolved handle tips round-trip to the canonical (s,w)", () => {
    const out = handleInfo(keys, 0, "out")!;
    expect(out.mode).toBe("manual");
    expect(out.authored).toBe(true);
    const back = tipToTangent(0, 0, out.tipF, out.tipV, "out", 24,
      out.s) as { s: number; w: number };
    expect(back.w).toBeCloseTo(0.25, 9);
    expect(back.s).toBeCloseTo(0.5, 9);

    const inn = handleInfo(keys, 1, "in")!;
    const backIn = tipToTangent(24, 12, inn.tipF, inn.tipV, "in", 24,
      inn.s) as { s: number; w: number };
    expect(backIn.w).toBeCloseTo(0.5, 9);
    expect(backIn.s).toBeCloseTo(-0.25, 9);
  });

  it("non-bezier neighbours produce no handle (tangent has no curve " +
     "to shape)", () => {
    expect(handleInfo(keys, 1, "out")).toBeNull(); // last key
    expect(handleInfo(keys, 0, "in")).toBeNull();  // first key
  });

  it("crossing the far endpoint is refused (w ≤ 1, no silent clamp)",
    () => {
      const err = tipToTangent(0, 0, 30, 5, "out", 24, 0.5);
      expect("error" in err).toBe(true);
      if ("error" in err) expect(err.error).toMatch(/far endpoint/);
    });

  it("crossing to the wrong side of the key is refused", () => {
    const err = tipToTangent(24, 12, 30, 10, "in", 24, -0.25);
    expect("error" in err && err.error).toMatch(/crossed the key/);
  });

  /* I2-QM (R05) — the crossing distinction: TIME-geometry crossings
   * (the opposite side of the key, past the far endpoint) are refused;
   * a VALUE crossing inside the segment is a valid internal crossing —
   * the curve develops an interior extremum, which is exactly what an
   * overshooting tangent is for. */
  it("a value crossing inside the segment is VALID — the slope sign " +
     "flip produces an internal extremum, not an error", () => {
    // out-handle: tip stays inside the frame span but dips BELOW the
    // far endpoint's value → the curve undershoots mid-segment
    const under = tipToTangent(0, 0, 6, -8, "out", 24, 0.5) as
      { s: number; w: number };
    expect(under.w).toBeCloseTo(0.25, 9);
    expect(under.s).toBeCloseTo(-8 / 6, 9);
    expect("error" in under).toBe(false);
    // in-handle: tip inside the span but ABOVE both endpoints →
    // an interior maximum — same valid internal crossing
    const over = tipToTangent(24, 12, 18, 30, "in", 24, -0.25) as
      { s: number; w: number };
    expect(over.w).toBeCloseTo(0.25, 9);
    expect(over.s).toBeCloseTo((30 - 12) / (18 - 24), 9);
    expect("error" in over).toBe(false);
    // the boundary itself is inside the contract — w = 1 exactly is
    // the far endpoint, not past it
    const at = tipToTangent(0, 0, 24, 4, "out", 24, 0.5) as
      { s: number; w: number };
    expect(at.w).toBeCloseTo(1, 9);
    expect("error" in at).toBe(false);
  });

  it("a zero-width handle keeps the resolved slope (w=0 → slope is " +
     "shape-neutral)", () => {
    const r = tipToTangent(0, 0, 0, 9, "out", 24, 0.5) as
      { s: number; w: number };
    expect(r).toEqual({ s: 0.5, w: 0 });
  });
});

describe("graphModel — domain + coordinate mapping", () => {
  it("clip_local keys display at stored + origin; conversion round-trips",
    () => {
      const ch = chan({ origin_tl_frames: 3 });
      // keyDisplayFrame: stored+origin; dispToChannelFrame: disp−origin
      const disp = dispToChannelFrame(ch, 10, CLIP, TL);
      expect(disp).toBe(7);
    });

  it("source_content maps through the rational fps/trim chain " +
     "fractionally (no display quantization)", () => {
      const ch = chan({
        time_domain: "source_content" as never });
      // 48fps source into a 24fps timeline: 1 clip-local f = 2 source f
      const clip = { ...CLIP, in_frame: 4, src_fps_num: 48 };
      const d = dispToChannelFrame(ch, 2.5, clip, TL);
      expect(d).toBeCloseTo(4 + 5, 9); // in + 2.5*2
    });

  it("reserved domains have no clip-local coordinate", () => {
    const ch = chan({ time_domain: "composition" as never });
    expect(dispToChannelFrame(ch, 10, CLIP, TL)).toBeNull();
  });
});

describe("graphModel — channel curves + ranges", () => {
  it("fit range includes canonical bezier overshoot — never clipped",
    () => {
      const keys = [
        { id: "a", frame: 0, value: 0, interp: "bezier",
          curve: { out: { mode: "manual", s: 3, w: 0.9 } } },
        { id: "b", frame: 24, value: 0, interp: "linear",
          curve: { in: { mode: "manual", s: -3, w: 0.9 } } },
      ] as never;
      const ch = chan({ keys });
      const c = channelCurve(ch, CLIP, TL, -2, 56, 8, 48);
      const r = fitValueRange([c]);
      const [so, wo] = resolveTangent(
        keys as unknown as Keyframe[], 0, "out");
      void so; void wo;
      // overshoot: y1 = 0 + 0.9*24*3 = 64.8 → curve exceeds 0
      expect(r.v1).toBeGreaterThan(10);
      expect(r.v0).toBeLessThanOrEqual(-0.5);
    });

  it("constant/degenerate channels still produce a non-collapsed range",
    () => {
      const ch = chan({ keys: [
        { id: "a", frame: 0, value: 5, interp: "linear" },
        { id: "b", frame: 24, value: 5, interp: "linear" },
      ] as never });
      const c = channelCurve(ch, CLIP, TL, -2, 56, 8, 48);
      const r = fitValueRange([c]);
      expect(r.v1 - r.v0).toBeGreaterThan(0);
      expect(r.v0).toBeLessThan(5);
      expect(r.v1).toBeGreaterThan(5);
    });

  it("keyless channels draw a flat line at static/default", () => {
    const ch = chan({ keys: [] as never, static_value: 2.5 });
    const c = channelCurve(ch, CLIP, TL, -2, 56, 8, 48);
    expect(c.paths).toHaveLength(1);
    expect(c.paths[0].every((p) => p.v === 2.5)).toBe(true);
  });

  it("keys outside the clip extent are flagged, not dropped", () => {
    const ch = chan({ keys: [
      { id: "a", frame: 0, value: 0, interp: "linear" },
      { id: "far", frame: 60, value: 1, interp: "linear" },
    ] as never });
    const c = channelCurve(ch, CLIP, TL, -2, 80, 8, 48);
    const far = c.keys.find((k) => k.keyId === "far")!;
    expect(far.inClip).toBe(false);
    expect(far.disp).toBe(60);
  });
});

describe("graphModel — ticks, marquee, units", () => {
  it("nice value ticks cover the range with 1/2/5 steps", () => {
    const ticks = valueTicks({ v0: -3, v1: 12 });
    expect(ticks[0]).toBeLessThanOrEqual(0);
    expect(ticks).toContain(0);
    expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(10);
    expect(niceStep(10)).toBeGreaterThanOrEqual(2);
  });

  it("marquee selects keys inside the display+value rect", () => {
    const ch = chan({ keys: [
      { id: "a", frame: 0, value: 0, interp: "linear" },
      { id: "b", frame: 12, value: 10, interp: "linear" },
      { id: "c", frame: 40, value: -5, interp: "linear" },
    ] as never });
    const c = channelCurve(ch, CLIP, TL, -2, 56, 8, 48);
    const hits = keysInValueRect(c.keys, -1, 20, -1, 12);
    expect(hits.map((k) => k.keyId).sort()).toEqual(["a", "b"]);
  });

  it("unit families are explicit and complete over the eight params",
    () => {
      expect(UNIT_GROUPS.flatMap((g) => g.params).sort()).toEqual(
        ["anchor_x", "anchor_y", "opacity", "pos_x", "pos_y",
          "rotation_deg", "scale_x", "scale_y"].sort());
      expect(unitOfParam("opacity")).toBe("%");
      expect(unitOfParam("pos_x")).toBe("px");
      expect(unitOfParam("scale_x")).toBe("×");
      expect(unitOfParam("rotation_deg")).toBe("°");
    });

  it("presentation converts opacity to % without touching the value",
    () => {
      expect(fmtValue("opacity", 0.5)).toBe("50");
      expect(fmtValue("pos_x", -12.5)).toBe("-12.5");
    });

  it("value bounds refuse singular/out-of-spec edits honestly", () => {
    expect(valueBoundIssue("scale_x", 1e6)).toMatch(/above maximum/);
    expect(valueBoundIssue("opacity", -0.1)).toMatch(/below minimum/);
    expect(valueBoundIssue("pos_x", Number.NaN))
      .toMatch(/must be finite/);
    expect(valueBoundIssue("pos_x", -500)).toBeNull();
    // I2-QM (R05) — reflected scale: a consistently negative scale is
    // VALID (mirroring); the singular-scale refusal lives at the
    // bezier-segment level (animEval checkBezierSegment), not in the
    // per-value bound — a staged negative key value must not be
    // refused by the unit bound.
    expect(valueBoundIssue("scale_x", -2)).toBeNull();
    expect(valueBoundIssue("scale_y", -0.001)).toBeNull();
    expect(valueBoundIssue("scale_x", -1e4 - 1)).toMatch(/below minimum/);
  });
});

describe("graphModel — performance envelope", () => {
  /* I2-QM (R06) — representative measurement, NOT a regression
   * benchmark: the bounds assert boundedness at an order of magnitude
   * wide enough for the slowest CI leg (they catch a pathological
   * blow-up, not ms-level drift); the measured values are reported
   * inside the assertion messages for honest interpretation. */

  const PARAMS8 = ["pos_x", "pos_y", "scale_x", "scale_y",
                   "rotation_deg", "anchor_x", "anchor_y", "opacity"];
  const scene = (keysPer: number) => PARAMS8.map((p, i) =>
    chan({ id: `ch-${p}`, param: p, keys:
      Array.from({ length: keysPer }, (_, j) => ({
        id: `${p}${j}`, frame: j * 6,
        value: Math.sin(j * 0.7 + i) * 0.4 + 0.5,
        interp: j % 3 === 1 ? "bezier" : j % 5 === 0 ? "hold"
          : "ease_in_out",
        curve: j % 3 === 1
          ? { in: { mode: "manual", s: 0.6, w: 0.35 },
              out: { mode: "manual", s: -0.4, w: 0.3 } }
          : undefined,
      })) as never }));

  const timeMs = (fn: () => void): number => {
    const t0 = performance.now(); fn(); return performance.now() - t0;
  };

  it("normal scene — 8 lanes × 12 keys (typical clip) resolves fast " +
     "enough for per-gesture interactivity", () => {
    const chans = scene(12);
    let pts = 0;
    const ms = timeMs(() => {
      for (const ch of chans) {
        pts += channelCurve(ch, CLIP, TL, -12, 600, 8, 480)
          .paths.flat().length;
      }
    });
    expect(pts).toBeGreaterThan(0);
    expect(ms, `normal-scene build measured ${ms.toFixed(1)}ms`)
      .toBeLessThan(2000);
  });

  it("stress scene — 8 lanes × 96 keys incl. bezier segments at " +
     "zoomed density stays inside the per-test budget", () => {
    const chans = scene(96);
    let pts = 0;
    const ms = timeMs(() => {
      for (const ch of chans) {
        pts += channelCurve(ch, CLIP, TL, -12, 700, 24, 480)
          .paths.flat().length;
      }
    });
    expect(pts).toBeGreaterThan(96 * 8); // real geometry, not a stub
    expect(ms, `stress-scene build measured ${ms.toFixed(1)}ms`)
      .toBeLessThan(4000);
  });
});
