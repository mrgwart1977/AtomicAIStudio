/** AVEP-4-I4 — trackingMath conformance units. */
import { describe, expect, it } from "vitest";
import {
  FIT_VIEW, confBand, correctionFrames, fitSource, hitTestObs,
  lostIntervals, lowConfidenceFrames, nextCopyName, nextFrame,
  srcFrameToTl, srcToView, stripWindow, trackHealth, viewToSrc,
  zoomAt,
} from "./trackingMath";
import type { TrackingObservation } from "../../../api/types";

const clip = { start_frames: 100, in_frame: 20, out_frame: 68,
               src_fps_num: 24, src_fps_den: 1 };
const detail = { fps_num: 24, fps_den: 1 };
const fracDetail = { fps_num: 30000, fps_den: 1001 };

describe("fit / pan / zoom mapping", () => {
  it("letterbox fit centers the source", () => {
    const f = fitSource(160, 90, 640, 480);
    expect(f.scale).toBeCloseTo(4);
    expect(f.offX).toBeCloseTo(0);
    expect(f.offY).toBeCloseTo(60);
  });
  it("srcToView / viewToSrc round-trip at identity", () => {
    const [vx, vy] = srcToView(40, 30, 160, 90, 640, 480, FIT_VIEW);
    const [sx, sy] = viewToSrc(vx, vy, 160, 90, 640, 480, FIT_VIEW);
    expect(sx).toBeCloseTo(40); expect(sy).toBeCloseTo(30);
  });
  it("round-trip under zoom+pan", () => {
    const view = { zoom: 2.5, panX: 13, panY: -7 };
    const [vx, vy] = srcToView(80, 45, 160, 90, 640, 480, view);
    const [sx, sy] = viewToSrc(vx, vy, 160, 90, 640, 480, view);
    expect(sx).toBeCloseTo(80); expect(sy).toBeCloseTo(45);
  });
  it("zoomAt keeps the pivot point stationary", () => {
    const v = { zoom: 1, panX: 0, panY: 0 };
    const pivot: [number, number] = [200, 150];
    const before = viewToSrc(pivot[0], pivot[1], 160, 90, 640, 480, v);
    const v2 = zoomAt(v, pivot[0], pivot[1], 640, 480, 1.3);
    const after = viewToSrc(pivot[0], pivot[1], 160, 90, 640, 480, v2);
    expect(after[0]).toBeCloseTo(before[0]);
    expect(after[1]).toBeCloseTo(before[1]);
    expect(v2.zoom).toBeCloseTo(1.3);
  });
  it("zoom clamps to bounds", () => {
    expect(zoomAt({ zoom: 100, panX: 0, panY: 0 }, 0, 0, 10, 10, 2)
      .zoom).toBe(32);
    expect(zoomAt({ zoom: 0.1, panX: 0, panY: 0 }, 0, 0, 10, 10, 0.5)
      .zoom).toBe(0.25);
  });
});

describe("hit testing", () => {
  const view = FIT_VIEW;
  it("hits a point observation inside tolerance", () => {
    const obs = { frame: 5, kind: "observed", visible: true,
      confidence: 0.9, provenance: {}, point: [40, 30] as [number, number] };
    const [vx, vy] = srcToView(40, 30, 160, 90, 640, 480, view);
    expect(hitTestObs(obs, vx + 2, vy, 160, 90, 640, 480, view, 6))
      .toBe("point");
    expect(hitTestObs(obs, vx + 40, vy, 160, 90, 640, 480, view, 6))
      .toBeNull();
  });
  it("hits a rect observation inside its bounds", () => {
    const obs = { frame: 5, kind: "observed", visible: true,
      confidence: 0.9, provenance: {},
      rect: [40, 30, 20, 10] as [number, number, number, number] };
    const [vx, vy] = srcToView(50, 35, 160, 90, 640, 480, view);
    expect(hitTestObs(obs, vx, vy, 160, 90, 640, 480, view, 4))
      .toBe("rect");
    const [ox, oy] = srcToView(120, 80, 160, 90, 640, 480, view);
    expect(hitTestObs(obs, ox, oy, 160, 90, 640, 480, view, 4))
      .toBeNull();
  });
});

describe("srcFrameToTl — exact occupancy inverse", () => {
  it("maps a pinned source frame to the first output frame that "
     + "presents it (integer rates)", () => {
    // cf = ceil((s-20)*24/24) = s-20 → n = 100 + s - 20
    expect(srcFrameToTl(clip, detail, 20)).toBe(100);
    expect(srcFrameToTl(clip, detail, 35)).toBe(115);
    expect(srcFrameToTl(clip, detail, 67)).toBe(147);
  });
  it("refuses frames outside the pinned extent", () => {
    expect(srcFrameToTl(clip, detail, 19)).toBeNull();
    expect(srcFrameToTl(clip, detail, 68)).toBeNull();
  });
  it("fractional timeline rate: multiple output frames can present "
     + "one source frame — returns the first", () => {
    // tl 29.97, src 24: cf = ceil(rel*tl/src) — rel=0 → cf=0 → n=100
    expect(srcFrameToTl(clip, fracDetail, 20)).toBe(100);
    // rel=1: cf = ceil(1*29.97/24)=2 → n=102; verify consistency with
    // sourceMapping: floor(20 + 1*24/29.97)=20, floor(20+2*24/29.97)=21
    expect(srcFrameToTl(clip, fracDetail, 21)).toBe(102);
  });
});

describe("observation analysis", () => {
  const obs: TrackingObservation[] = [
    { frame: 0, kind: "observed", visible: true, confidence: 0.9,
      provenance: {} },
    { frame: 1, kind: "lost", visible: false, confidence: null,
      provenance: {} },
    { frame: 2, kind: "unavailable", visible: false, confidence: null,
      provenance: {} },
    { frame: 3, kind: "corrected", visible: true, confidence: 1,
      provenance: {}, correction_id: "c1" },
    { frame: 4, kind: "observed", visible: true, confidence: 0.2,
      provenance: {} },
    { frame: 5, kind: "occluded", visible: false, confidence: null,
      provenance: {} },
  ];
  it("lostIntervals coalesces contiguous bad spans", () => {
    expect(lostIntervals(obs)).toEqual(
      [{ from: 1, to: 2 }, { from: 5, to: 5 }]);
  });
  it("correctionFrames picks corrected + correction_id rows", () => {
    expect(correctionFrames(obs)).toEqual([3]);
  });
  it("lowConfidenceFrames sorts by confidence then frame", () => {
    expect(lowConfidenceFrames(obs, 0.5)).toEqual(
      [{ frame: 4, conf: 0.2 }]);
  });
  it("nextFrame wraps in both directions", () => {
    expect(nextFrame([3, 9, 15], 3, 1)).toBe(9);
    expect(nextFrame([3, 9, 15], 15, 1)).toBe(3);
    expect(nextFrame([3, 9, 15], 3, -1)).toBe(15);
    expect(nextFrame([], 3, 1)).toBeNull();
  });
});

describe("presentation helpers", () => {
  it("confBand partitions confidence", () => {
    expect(confBand(null)).toBe(0);
    expect(confBand(0.2)).toBe(1);
    expect(confBand(0.5)).toBe(2);
    expect(confBand(0.9)).toBe(3);
  });
  it("stripWindow bounds the strip around the playhead", () => {
    expect(stripWindow(10, 100, 6)).toEqual({ from: 4, to: 16 });
    expect(stripWindow(2, 100, 6)).toEqual({ from: 0, to: 12 });
    expect(stripWindow(97, 100, 6)).toEqual({ from: 87, to: 99 });
    expect(stripWindow(5, 10, 6)).toEqual({ from: 0, to: 9 });
  });
  it("nextCopyName dedupes deterministically", () => {
    expect(nextCopyName(["a"], "a copy")).toBe("a copy");
    expect(nextCopyName(["a", "a copy"], "a copy")).toBe("a copy 2");
  });
});

describe("trackHealth — Package J review summary", () => {
  const OBS = (frame: number, kind: TrackingObservation["kind"],
               confidence: number | null = 0.9,
               correction_id?: string): TrackingObservation =>
    ({ frame, kind, visible: true, confidence,
       provenance: {}, correction_id,
       point: [1, 2] } as TrackingObservation);
  const trk = (enabled: boolean, minC: number,
               obs: TrackingObservation[]) =>
    ({ enabled, doc: { observations: obs,
                       method: { min_confidence: minC } } });

  it("counts enabled, lost, corrected and per-target low-confidence",
     () => {
    const h = trackHealth([
      trk(true, 0.5, [OBS(0, "observed", 0.9),
                      OBS(1, "lost", null),
                      OBS(2, "corrected", 0.9, "c1"),
                      OBS(3, "observed", 0.4)]),
      trk(false, 0.5, [OBS(0, "occluded", null),
                       OBS(1, "observed", 0.8)]),
    ]);
    expect(h).toEqual({ targets: 2, enabled: 1,
                        lost: 2, corrected: 1, lowConf: 1 });
  });
  it("honours each target's own min_confidence", () => {
    const h = trackHealth([
      trk(true, 0.8, [OBS(0, "observed", 0.7)]),
      trk(true, 0.3, [OBS(0, "observed", 0.7)]),
    ]);
    expect(h.lowConf).toBe(1);
  });
});
