/** AVEP-4-I4 — trackingWsAssist bounded-grammar units. */
import { describe, expect, it } from "vitest";
import {
  parseTrackingWsIntent, planTrackingWs, TRACKING_WS_TRIGGER,
} from "./trackingWsAssist";
import type {
  TimelineClip, TimelineDetail, TrackingObservation,
  TrackingTrackRow,
} from "../../../api/types";

const obs = (frame: number, kind: TrackingObservation["kind"],
             conf: number | null = null,
             correction_id: string | null = null):
    TrackingObservation =>
  ({ frame, kind, visible: kind !== "lost" && kind !== "unavailable",
     confidence: conf, provenance: {},
     ...(correction_id ? { correction_id } : {}) });

const mkTrack = (rows: TrackingObservation[],
                 kind: "point" | "rect" = "point"):
    TrackingTrackRow => ({
  id: "trk-1", contract: "atomic-track/v1", kind,
  name: "hero", enabled: true, timeline_id: "tl1",
  clip_id: "clip1", source_asset_id: "a1",
  doc: {
    schema: "atomic-track/v1", track_id: "trk-1", kind,
    name: "hero", enabled: true,
    method: { name: "ncc-template", template_px: 16,
      search_radius_px: 24, min_confidence: 0.55,
      occlude_confidence: 0.25, ambiguity_margin: 0.08,
      reacquire_frames: 8, interp: "linear", bridge_lost: false },
    source: { asset_id: "a1", sha256: "x", width: 160, height: 90,
      frames: 96, fps_num: 24, fps_den: 1 },
    clip_id: "clip1", timeline_id: "tl1",
    anchor: { frame: 0, point: [80, 45] },
    observations: rows, revision: 3, extension: {} },
  revision: 3, created_at: "", updated_at: "" });

const clip = { id: "clip1", start_frames: 100, in_frame: 0,
  out_frame: 96, src_fps_num: 24, src_fps_den: 1,
  source_asset_id: "a1" } as unknown as TimelineClip;
const detail = { id: "tl1", fps_num: 24, fps_den: 1 } as
  unknown as TimelineDetail;
const ctx = (t: TrackingTrackRow | null, srcFrame = 10) =>
  ({ clip, detail, track: t, srcFrame, srcFrames: 96 });

const WITH_LOST = mkTrack([
  obs(0, "observed", 0.9), obs(1, "observed", 0.9),
  obs(2, "lost"), obs(3, "unavailable"), obs(4, "occluded"),
  obs(5, "observed", 0.3), obs(6, "observed", 0.8),
  obs(7, "corrected", 1.0, "c1"), obs(8, "lost"),
]);

describe("trigger + parsing", () => {
  it("fires on lost/low-confidence nav wording", () => {
    for (const s of ["find the lost frames",
                     "go to the next unavailable observation",
                     "locate low-confidence areas",
                     "previous lost interval"]) {
      expect(TRACKING_WS_TRIGGER.test(s), s).toBe(true);
    }
  });
  it("fires on filter/explain/coord-correction wording", () => {
    for (const s of ["show only corrected",
                     "clear the filter", "show everything",
                     "why is this lost", "what does unverified mean",
                     "move it to (412, 87)",
                     "correct the target to 100,200"]) {
      expect(TRACKING_WS_TRIGGER.test(s), s).toBe(true);
    }
  });
  it("does not fire on unrelated prompts", () => {
    for (const s of ["fade in over 2s", "zoom out",
                     "add a new lane", "render the preview"]) {
      expect(TRACKING_WS_TRIGGER.test(s), s).toBe(false);
    }
  });
  it("parses correction coordinates + frame override", () => {
    const i = parseTrackingWsIntent(
      "correct the target to (412, 87) at frame 20");
    expect(i.overrides.correctPoint).toEqual([412, 87]);
    expect(i.overrides.correctFrame).toBe(20);
  });
  it("parses the low-confidence threshold", () => {
    const i = parseTrackingWsIntent(
      "find weak observations below 0.4");
    expect(i.overrides.navKind).toBe("lowconf");
    expect(i.overrides.threshold).toBeCloseTo(0.4);
  });
});

describe("plan — locate lost intervals", () => {
  it("navigates to the next lost span and discloses the count", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "find the lost frames"), ctx(WITH_LOST, 5));
    expect(p.ok).toBe(true);
    expect(p.steps[0].command).toBeNull();
    expect(p.steps[0].navSrcFrame).toBe(8);
    expect(p.explain.join(" ")).toContain("lost/unavailable");
    expect(p.explain.join(" ")).toContain("2–4");
  });
  it("previous walks backwards", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "previous lost interval"), ctx(WITH_LOST, 5));
    expect(p.steps[0].navSrcFrame).toBe(2);
  });
  it("wraps when no later span exists", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "find lost frames"), ctx(WITH_LOST, 90));
    expect(p.steps[0].navSrcFrame).toBe(2);
  });
  it("explains honestly when nothing is lost", () => {
    const t = mkTrack([obs(0, "observed", 0.9), obs(1, "corrected", 1)]);
    const p = planTrackingWs(parseTrackingWsIntent(
      "find lost frames"), ctx(t));
    expect(p.ok).toBe(true);
    expect(p.steps[0].command).toBeNull();
    expect(p.steps[0].navSrcFrame).toBeUndefined();
    expect(p.steps[0].explain?.join(" ")).toContain("no lost");
  });
  it("refuses with no selected target", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "find lost frames"), ctx(null));
    expect(p.ok).toBe(false);
    expect(p.issues.join(" ")).toContain("no tracked target");
  });
});

describe("plan — locate low-confidence", () => {
  it("navigates to the weakest row after the playhead", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "next low-confidence observation"), ctx(WITH_LOST, 4));
    expect(p.steps[0].navSrcFrame).toBe(5);
    expect(p.explain.join(" ")).toContain("0.30");
  });
  it("honours an explicit threshold", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "find weak observations below 0.2"), ctx(WITH_LOST, 0));
    expect(p.ok).toBe(true);
    expect(p.steps[0].explain?.join(" ")).toContain(
      "no observations below");
  });
});

describe("plan — explicit-coordinate correction", () => {
  it("stages a governed trk.correct step", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "move it to (412, 87)"), ctx(WITH_LOST, 10));
    expect(p.ok).toBe(true);
    const s = p.steps[0];
    expect(s.command).toBe("track.ops");
    expect(s.ops).toEqual([
      { op: "trk.correct", frame: 10,
        geometry: { point: [412, 87] } }]);
  });
  it("honours 'at frame N'", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "correct it to 100, 200 at frame 20"), ctx(WITH_LOST, 10));
    expect((p.steps[0].ops![0] as { frame: number }).frame).toBe(20);
  });
  it("refuses rect tracks for point-coordinate corrections", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "move it to (412, 87)"), ctx(mkTrack(WITH_LOST.doc
        .observations, "rect")));
    expect(p.ok).toBe(false);
    expect(p.issues.join(" ")).toContain("region track");
  });
});

describe("plan — review filters + explain", () => {
  it("'show only corrected' stages a filter step", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "show only corrected"), ctx(WITH_LOST));
    expect(p.ok).toBe(true);
    expect(p.steps[0].command).toBeNull();
    expect(p.steps[0].filter).toEqual(
      { state: "corrected", enabledOnly: false,
        belowConfidence: null });
  });
  it("'clear the filter' resets", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "clear the filter"), ctx(WITH_LOST));
    expect(p.steps[0].filter).toEqual(
      { state: null, enabledOnly: false, belowConfidence: null });
  });
  it("'show only low-confidence' sets the confidence filter", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "show only low-confidence rows"), ctx(WITH_LOST));
    expect(p.steps[0].filter).toEqual(
      { state: null, enabledOnly: false, belowConfidence: 0.6 });
  });
  it("'why is this lost' explains the state at the playhead", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "why is this lost"), ctx(WITH_LOST, 2));
    expect(p.ok).toBe(true);
    const ex = p.steps[0].explain?.join(" ") ?? "";
    expect(ex).toContain("'lost'");
    expect(ex).toContain("frame 2");
  });
  it("explain on 'unverified' needs no target", () => {
    const p = planTrackingWs(parseTrackingWsIntent(
      "what does unverified mean"), ctx(null));
    expect(p.ok).toBe(true);
    expect(p.steps[0].explain?.join(" ")).toContain("verified");
  });
});

describe("plan — honesty", () => {
  it("issues when nothing parses", () => {
    const i = parseTrackingWsIntent("blah blooh");
    const p = planTrackingWs(i, ctx(WITH_LOST));
    expect(p.ok).toBe(false);
    expect(p.issues.length).toBeGreaterThan(0);
  });
});
