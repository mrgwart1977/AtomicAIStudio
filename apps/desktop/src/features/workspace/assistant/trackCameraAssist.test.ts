/** AVEP-4-I3 — bounded tracking-camera grammar + planner tests.
 *
 * Deterministic parsing only: recognized spans consumed, ambiguity
 * and unsupported wording become issues — never mutations. Plans are
 * ordered governed steps (create → ops) riding trackcamera.*.
 */
import { describe, expect, it } from "vitest";
import {
  parseTrackCamIntent, planTrackCamera, TRACKCAM_TRIGGER,
} from "./trackCameraAssist";

const TRACKS = [
  { id: "trk-1", name: "hero", enabled: true, clip_id: "clip-1" },
  { id: "trk-2", name: "villain", enabled: true, clip_id: "clip-1" },
];

const CTX = {
  existingCameras: [{ id: "cam-a", name: "Hero" }],
  boundCameraIds: [] as string[],
  resolvedCameraId: "cam-a" as string | null,
  tracks: TRACKS,
  clipId: "clip-1",
  timelineId: "tl-1",
  clipTrackIds: ["trk-1", "trk-2"],
};

describe("tracking-camera grammar triggers", () => {
  it("fires on tracking-camera and subject-pursuit vocabulary", () => {
    for (const s of [
      "tracking camera follow the subject",
      "track-cam the hero",
      "follow the subject",
      "follow the tracked character",
      "keep the subject in frame",
      "frame the group",
      "center the subject",
      "camera track the subject",
      "tracked shot follows the actor",
    ]) {
      expect(TRACKCAM_TRIGGER.test(s), s).toBe(true);
    }
  });
  it("does not fire on clip-follow / camera-only / spatial wording", () => {
    for (const s of [
      "follow this clip",
      "lock onto the clip",
      "make a close-up camera",
      "pan left over 2 seconds",
      "track the subject",            // the tracking grammar's own verb
      "orbit around the path",
    ]) {
      expect(TRACKCAM_TRIGGER.test(s), s).toBe(false);
    }
  });
});

describe("parseTrackCamIntent — recipe families", () => {
  it("'follow the subject' is the base recipe", () => {
    const i = parseTrackCamIntent("follow the subject");
    expect(i.overrides.recipe).toBe("follow");
    expect(i.issues).toEqual([]);
  });
  it("'center the subject' selects the center recipe + preset", () => {
    const i = parseTrackCamIntent("center the subject");
    expect(i.overrides.recipe).toBe("center");
    expect(i.overrides.preset).toBe("center");
  });
  it("'frame the group' targets every clip track", () => {
    const i = parseTrackCamIntent("frame the group");
    expect(i.overrides.recipe).toBe("group");
    expect(i.overrides.allSubjects).toBe(true);
  });
  it("'both subjects' is group framing too", () => {
    const i = parseTrackCamIntent(
      "follow both subjects");
    expect(i.overrides.allSubjects).toBe(true);
  });
  it("smooth / conservative / reacquire / override recipes", () => {
    expect(parseTrackCamIntent(
      "follow the subject smooth camera movement")
      .overrides.recipe).toBe("smooth");
    expect(parseTrackCamIntent(
      "follow the subject conservative tracking")
      .overrides.recipe).toBe("conservative");
    expect(parseTrackCamIntent(
      "follow the subject smooth reacquisition")
      .overrides.recipe).toBe("reacquire");
    expect(parseTrackCamIntent(
      "follow the subject preserve my manual corrections")
      .overrides.recipe).toBe("override");
  });
  it("conflicting recipe families are an issue — never merged", () => {
    const i = parseTrackCamIntent(
      "smooth camera follow conservative tracking of the subject");
    expect(i.issues.length).toBeGreaterThan(0);
  });
});

describe("parseTrackCamIntent — targets + composition", () => {
  it("resolves a named track verbatim", () => {
    const i = parseTrackCamIntent(
      "follow the subject track 'hero'");
    expect(i.overrides.trackName).toBe("hero");
  });
  it("composition presets map to backend enum values", () => {
    expect(parseTrackCamIntent("center the subject")
      .overrides.preset).toBe("center");
    expect(parseTrackCamIntent(
      "follow the subject upper third")
      .overrides.preset).toBe("upper_third");
    expect(parseTrackCamIntent(
      "follow the subject lower third")
      .overrides.preset).toBe("lower_third");
    expect(parseTrackCamIntent(
      "follow the subject group center")
      .overrides.preset).toBe("group_center");
    expect(parseTrackCamIntent(
      "follow the subject safe composition")
      .overrides.preset).toBe("safe");
  });
  it("left/right third anchors resolve to fractions", () => {
    const l = parseTrackCamIntent(
      "follow the subject on the left third");
    expect(l.overrides.anchorUv).toEqual([1 / 3, 0.5]);
    const r = parseTrackCamIntent(
      "follow the subject on the right third");
    expect(r.overrides.anchorUv).toEqual([2 / 3, 0.5]);
    expect(parseTrackCamIntent(
      "follow the subject left third right third")
      .issues.length).toBeGreaterThan(0);
  });
  it("headroom / lead room / safe margins parse as fractions", () => {
    const i = parseTrackCamIntent(
      "follow the subject headroom 0.2 lead room 0.1 " +
      "safe margins 0.05");
    expect(i.overrides.headroom).toBeCloseTo(0.2);
    expect(i.overrides.leadRoom).toBeCloseTo(0.1);
    expect(i.overrides.safeMargins).toEqual([0.05, 0.05]);
  });
  it("lead direction selects the authored lead-room mode", () => {
    const i = parseTrackCamIntent(
      "follow the subject lead room 0.15 lead to the right");
    expect(i.overrides.leadRoom).toBeCloseTo(0.15);
    expect(i.overrides.leadDirection).toBe("right");
  });
  it("rejects unusable fraction bounds honestly", () => {
    expect(parseTrackCamIntent("follow the subject headroom 2")
      .issues.length).toBeGreaterThan(0);
    expect(parseTrackCamIntent("follow the subject safe margins 0.9")
      .issues.length).toBeGreaterThan(0);
  });
});

describe("parseTrackCamIntent — motion / zoom / policy / state", () => {
  it("tau / dead zone / damping / speed / accel / axes", () => {
    const i = parseTrackCamIntent(
      "follow the subject tau 0.4 dead zone 0.1 damping 0.2 " +
      "max speed 300 max accel 1500 x only");
    const o = i.overrides;
    expect(o.tauSeconds).toBe(0.4);
    expect(o.deadZone).toEqual([0.1, 0.1]);
    expect(o.damping).toBe(0.2);
    expect(o.maxSpeed).toBe(300);
    expect(o.maxAccel).toBe(1500);
    expect(o.axes).toBe("x");
  });
  it("conflicting axes are an issue", () => {
    expect(parseTrackCamIntent(
      "follow the subject x only y only").issues.length)
      .toBeGreaterThan(0);
  });
  it("adaptive zoom + limit zoom", () => {
    const i = parseTrackCamIntent(
      "follow the subject adaptive zoom limit zoom to 1.8x");
    expect(i.overrides.adaptiveZoom).toBe(true);
    expect(i.overrides.maxZoom).toBe(1.8);
  });
  it("confidence threshold + lost-target policies", () => {
    const i = parseTrackCamIntent(
      "follow the subject confidence 0.4 hold on loss");
    expect(i.overrides.confidenceMin).toBe(0.4);
    expect(i.overrides.lossPolicy).toBe("hold_last");
    expect(parseTrackCamIntent(
      "follow the subject fall back to authored")
      .overrides.lossPolicy).toBe("authored");
    expect(parseTrackCamIntent(
      "follow the subject refuse when the subject is lost")
      .overrides.lossPolicy).toBe("refuse");
    expect(parseTrackCamIntent(
      "follow the subject hold on loss refuse when lost")
      .issues.length).toBeGreaterThan(0);
  });
  it("reacquire over N frames", () => {
    expect(parseTrackCamIntent(
      "follow the subject reacquire over 12 frames")
      .overrides.reacquireFrames).toBe(12);
  });
  it("weight / prioritize / optional target flags", () => {
    const i = parseTrackCamIntent(
      "follow both subjects weight 2 prioritize the first target");
    expect(i.overrides.weight).toBe(2);
    expect(i.overrides.prioritizeFirst).toBe(true);
    expect(parseTrackCamIntent(
      "follow the subject optional target")
      .overrides.required).toBe(false);
  });
  it("manual-override preservation + explicit correction", () => {
    const p = parseTrackCamIntent(
      "follow the subject preserve my manual keyframes");
    expect(p.overrides.preserveManual).toBe(true);
    const c = parseTrackCamIntent(
      "follow the subject apply explicit correction dx 10 dy -5");
    expect(c.overrides.overrideDelta).toEqual([10, -5]);
  });
  it("window frames + enable + named camera", () => {
    const i = parseTrackCamIntent(
      "follow the subject from frame 10 to frame 90 " +
      "on camera 'Hero' and enable it");
    expect(i.overrides.windowFrom).toBe(10);
    expect(i.overrides.windowTo).toBe(90);
    expect(i.overrides.cameraName).toBe("Hero");
    expect(i.overrides.enable).toBe(true);
  });
  it("reports leftover unsupported words", () => {
    const i = parseTrackCamIntent(
      "follow the subject telepathically");
    expect(i.issues.some((s) => s.includes("telepathically")))
      .toBe(true);
  });
});

describe("planTrackCamera", () => {
  it("plans create → ops when the camera has no binding", () => {
    const p = planTrackCamera(
      parseTrackCamIntent("follow the subject"), CTX);
    expect(p.ok).toBe(true);
    expect(p.steps.map((s) => s.command)).toEqual(
      ["trackcamera.create", "trackcamera.ops"]);
    expect(p.targetCameraId).toBe("cam-a");
    expect(p.targetTrackIds).toEqual(["trk-1"]);
    expect(p.ops[0]).toMatchObject({ op: "tcam.targets",
      targets: [{ track_id: "trk-1", weight: 1.0,
                  priority: 0, required: true }] });
    expect(p.timelineId).toBe("tl-1");
  });
  it("reconfigures in place when the camera already owns a binding", () => {
    const p = planTrackCamera(
      parseTrackCamIntent("follow the subject tau 0.4"),
      { ...CTX, boundCameraIds: ["cam-a"] });
    expect(p.ok).toBe(true);
    expect(p.steps.map((s) => s.command))
      .toEqual(["trackcamera.ops"]);
    expect(p.ops).toContainEqual(
      { op: "tcam.smooth", tau_seconds: 0.4 });
  });
  it("'frame the group' declares every clip track", () => {
    const p = planTrackCamera(
      parseTrackCamIntent("frame the group"), CTX);
    expect(p.ok).toBe(true);
    expect(p.targetTrackIds).toEqual(["trk-1", "trk-2"]);
    const tg = p.ops.find((o) => o.op === "tcam.targets");
    expect(tg).toMatchObject({ targets: [
      { track_id: "trk-1" }, { track_id: "trk-2" }] });
  });
  it("'prioritize the first target' bumps its priority", () => {
    const p = planTrackCamera(parseTrackCamIntent(
      "follow both subjects prioritize the first target"), CTX);
    const tg = p.ops.find((o) => o.op === "tcam.targets");
    expect(tg).toMatchObject({ targets: [
      { track_id: "trk-1", priority: 1 },
      { track_id: "trk-2", priority: 0 }] });
  });
  it("lead room with a direction stages the authored mode", () => {
    const p = planTrackCamera(parseTrackCamIntent(
      "follow the subject lead room 0.1 lead to the right"), CTX);
    expect(p.ops).toContainEqual({ op: "tcam.leadroom",
      mode: "authored", fraction: 0.1, direction: [1, 0] });
    const auto = planTrackCamera(parseTrackCamIntent(
      "follow the subject lead room 0.1"), CTX);
    expect(auto.ops).toContainEqual({ op: "tcam.leadroom",
      mode: "auto", fraction: 0.1 });
  });
  it("loss policies + reacquire stage tcam.loss ops", () => {
    const p = planTrackCamera(parseTrackCamIntent(
      "follow the subject hold on loss reacquire over 8 frames"),
      CTX);
    expect(p.ops).toContainEqual(
      { op: "tcam.loss", policy: "hold_last" });
    expect(p.ops).toContainEqual(
      { op: "tcam.loss", reacquire_frames: 8 });
    const a = planTrackCamera(parseTrackCamIntent(
      "follow the subject fall back to authored"), CTX);
    expect(a.ops).toContainEqual(
      { op: "tcam.loss", policy: "authored" });
  });
  it("conservative recipe stages smooth + confidence + hold", () => {
    const p = planTrackCamera(parseTrackCamIntent(
      "follow the subject conservative tracking"), CTX);
    expect(p.ops).toContainEqual(
      { op: "tcam.smooth", tau_seconds: 0.45 });
    expect(p.ops).toContainEqual(
      { op: "tcam.confidence", min: 0.35 });
    expect(p.ops).toContainEqual(
      { op: "tcam.loss", policy: "hold_last" });
  });
  it("override preservation keeps contribution enabled", () => {
    const p = planTrackCamera(parseTrackCamIntent(
      "follow the subject preserve my manual keyframes"), CTX);
    expect(p.ops).toContainEqual({ op: "tcam.override",
      enabled: true, contribution_enabled: true });
    expect(p.explain.join(" ").toLowerCase())
      .toContain("authored channels untouched");
  });
  it("'and enable it' stages tcam.enable with the export caveat", () => {
    const p = planTrackCamera(parseTrackCamIntent(
      "follow the subject and enable it"), CTX);
    expect(p.ops).toContainEqual({ op: "tcam.enable" });
    expect(p.explain.join(" ").toLowerCase())
      .toContain("export renders");
  });
  it("targets a named camera; refuses an unknown name", () => {
    const ok = planTrackCamera(parseTrackCamIntent(
      "follow the subject on camera 'Hero'"), CTX);
    expect(ok.ok).toBe(true);
    expect(ok.targetCameraId).toBe("cam-a");
    const bad = planTrackCamera(parseTrackCamIntent(
      "follow the subject on camera 'Ghost'"), CTX);
    expect(bad.ok).toBe(false);
    expect(bad.issues[0]).toContain("Ghost");
  });
  it("refuses a named track that does not exist — never fabricates", () => {
    const p = planTrackCamera(parseTrackCamIntent(
      "follow the subject track 'ghost'"), CTX);
    expect(p.ok).toBe(false);
    expect(p.issues[0]).toContain("ghost");
  });
  it("refuses when no camera resolves and none is named", () => {
    const p = planTrackCamera(
      parseTrackCamIntent("follow the subject"),
      { ...CTX, resolvedCameraId: null });
    expect(p.ok).toBe(false);
    expect(p.issues[0]).toContain("no camera");
  });
  it("refuses when the clip carries no tracks", () => {
    const p = planTrackCamera(
      parseTrackCamIntent("follow the subject"),
      { ...CTX, clipTrackIds: [] });
    expect(p.ok).toBe(false);
    expect(p.issues[0]).toContain("no tracks");
  });
  it("parse issues gate the plan", () => {
    const p = planTrackCamera(parseTrackCamIntent(
      "follow the subject telepathically"), CTX);
    expect(p.ok).toBe(false);
    expect(p.steps).toEqual([]);
  });
});
