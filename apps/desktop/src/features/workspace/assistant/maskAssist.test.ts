/** AVEP-4-I2 — bounded masking grammar + planner tests.
 *
 * Deterministic parsing only: recognized spans consumed, ambiguity
 * and unsupported wording become issues — never mutations. Plans
 * produce ORDERED governed steps (create → ops → reorder →
 * duplicate → delete); every step previews + commits through the
 * mask bridge on explicit approval only.
 */
import { describe, expect, it } from "vitest";
import {
  MASK_TRIGGER, MASK_GUARD, parseMaskIntent, planMask,
} from "./maskAssist";
import type { MaskShape } from "../anim/maskBridge";

const RECT: MaskShape = { kind: "rect",
  rect: { cx: 320, cy: 180, w: 160, h: 90, rotation_deg: 0 } };

const CTX = {
  masks: [] as { id: string; name: string; enabled: boolean;
                 revision: number; kind: string }[],
  selectedMaskId: null as string | null,
  srcFrame: 40,
  sourceW: 640,
  sourceH: 360,
  tracks: [] as { id: string; name: string; kind: string }[],
  evalShape: RECT as MaskShape | null,
};
const EXISTING = [
  { id: "msk-1", name: "face", enabled: true, revision: 3,
    kind: "rect" },
  { id: "msk-2", name: "bg", enabled: true, revision: 1,
    kind: "ellipse" },
];
const TRACKS = [{ id: "trk-1", name: "hero", kind: "point" },
                { id: "trk-2", name: "", kind: "rect" }];

describe("mask grammar triggers", () => {
  it("fires on masking vocabulary only", () => {
    for (const s of [
      "create a mask", "mask this", "the matte", "rotoscope it",
      "roto this", "unmask",
    ]) {
      expect(MASK_TRIGGER.test(s), s).toBe(true);
    }
  });
  it("does not fire on track/camera/spatial-only wording", () => {
    for (const s of [
      "track this", "pan left over 2 seconds", "follow this clip",
      "apply the drift preset", "add an audio track",
    ]) {
      expect(MASK_TRIGGER.test(s), s).toBe(false);
    }
  });
  it("the lane guard excludes non-mask domain wording", () => {
    expect(MASK_GUARD.test("audio mask lane")).toBe(true);
    expect(MASK_GUARD.test("create a mask")).toBe(false);
  });
});

describe("parseMaskIntent", () => {
  it("parses a bare create as the recommended rectangle default", () => {
    const i = parseMaskIntent("create a mask");
    expect(i.overrides.createKind).toBe("rect");
    expect(i.issues).toEqual([]);
  });
  it("parses each shape kind; conflicting kinds issue", () => {
    for (const [s, k] of [
      ["create a rectangle mask", "rect"],
      ["new ellipse mask", "ellipse"],
      ["an oval mask", "ellipse"],
      ["make a polygon mask", "polygon"],
      ["bezier mask please", "bezier"],
      ["a spline mask", "bezier"],
    ] as const) {
      expect(parseMaskIntent(s).overrides.createKind, s).toBe(k);
    }
    const both = parseMaskIntent(
      "create a rect mask and an ellipse mask");
    expect(both.issues.some((x) => x.includes("shape kinds")))
      .toBe(true);
  });
  it("parses supplied polygon vertices", () => {
    const i = parseMaskIntent(
      "create a polygon mask with vertices (10,20) (100,20) " +
      "(100,80) (10,80)");
    expect(i.overrides.createKind).toBe("polygon");
    expect(i.overrides.polygonPoints).toEqual(
      [[10, 20], [100, 20], [100, 80], [10, 80]]);
    expect(i.issues).toEqual([]);
  });
  it("fewer than 3 supplied points issues", () => {
    const i = parseMaskIntent(
      "create a polygon mask with points (10,20) (100,20)");
    expect(i.issues.some((x) => x.includes("at least 3")))
      .toBe(true);
  });
  it("parses feather / expand / contract / opacity", () => {
    const i = parseMaskIntent(
      "feather the mask by 12 and expand by 4, opacity 60%");
    expect(i.overrides.feather).toBe(12);
    expect(i.overrides.expand).toBe(4);
    expect(i.overrides.opacity).toBe(0.6);
    const c = parseMaskIntent("contract the mask by 8");
    expect(c.overrides.expand).toBe(-8);
    const both = parseMaskIntent("expand by 4 and contract by 2");
    expect(both.issues.some((x) =>
      x.includes("expand and contract"))).toBe(true);
  });
  it("parses invert and combine modes; conflicts issue", () => {
    expect(parseMaskIntent("invert the mask").overrides.invert)
      .toBe(true);
    expect(parseMaskIntent("make it subtract").overrides.combine)
      .toBe("subtract");
    const both = parseMaskIntent("subtract and intersect the mask");
    expect(both.issues.some((x) =>
      x.includes("combine modes"))).toBe(true);
  });
  it("parses enable/disable, stack moves, duplicate, delete", () => {
    expect(parseMaskIntent("disable the mask").overrides.disable)
      .toBe(true);
    const both = parseMaskIntent("enable and disable the mask");
    expect(both.issues.some((x) =>
      x.includes("enable and disable"))).toBe(true);
    expect(parseMaskIntent("move the mask up").overrides.move)
      .toBe("up");
    expect(parseMaskIntent(
      "bring the mask to top of the stack").overrides.move)
      .toBe("top");
    expect(parseMaskIntent("duplicate the mask").overrides.duplicate)
      .toBe(true);
    expect(parseMaskIntent("delete the mask").overrides.delete)
      .toBe(true);
    expect(parseMaskIntent("unmask it").overrides.delete).toBe(true);
  });
  it("parses keys and geometry animation ranges", () => {
    const i = parseMaskIntent(
      "animate the mask geometry between frames 10 and 40");
    expect(i.overrides.animFrom).toBe(10);
    expect(i.overrides.animTo).toBe(40);
    expect(parseMaskIntent(
      "add a keyframe at frame 24").overrides.keyFrame).toBe(24);
  });
  it("parses pin-correction at a frame or the selected frame", () => {
    expect(parseMaskIntent(
      "pin a correction at frame 9").overrides.correctFrame).toBe(9);
    expect(parseMaskIntent(
      "correct the mask here").overrides.correctFrame).toBe(-1);
  });
  it("parses bind / unbind and lost policies", () => {
    const b = parseMaskIntent(
      "attach the mask to track 'hero'");
    expect(b.overrides.bindTrack).toBe("hero");
    expect(parseMaskIntent("unbind the mask").overrides.unbind)
      .toBe(true);
    expect(parseMaskIntent(
      "hold the last valid transform when tracking is lost")
        .overrides.lostPolicy).toBe("hold_last");
    expect(parseMaskIntent(
      "use authored geometry when lost").overrides.lostPolicy)
      .toBe("use_authored");
    expect(parseMaskIntent(
      "refuse when lost").overrides.lostPolicy).toBe("refuse");
  });
  it("reports leftover unsupported words", () => {
    const i = parseMaskIntent("mask the zorblax framus");
    expect(i.issues.some((x) => x.includes("didn't understand")))
      .toBe(true);
  });
});

describe("planMask", () => {
  it("plans create on a shape request (enabled default)", () => {
    const p = planMask(parseMaskIntent("create a rectangle mask"),
      CTX);
    expect(p.ok).toBe(true);
    expect(p.steps.map((s) => s.command)).toEqual(["mask.create"]);
    expect(p.create?.shape.kind).toBe("rect");
    expect(p.create?.enabled).toBe(true);
    expect(p.targetMaskId).toBeNull();
  });
  it("creates a polygon from supplied vertices", () => {
    const p = planMask(parseMaskIntent(
      "create a polygon mask with vertices (10,20) (100,20) " +
      "(100,80) (10,80)"), CTX);
    expect(p.ok).toBe(true);
    const v = (p.create?.shape.polygon as {
      vertices: { id: string; x: number; y: number }[] }).vertices;
    expect(v).toHaveLength(4);
    expect(v[2]).toEqual({ id: "v2", x: 100, y: 80 });
  });
  it("carries property overrides on the create step", () => {
    const p = planMask(parseMaskIntent(
      "create a rect mask, feather by 8, opacity 50%, inverted"), CTX);
    expect(p.create?.feather).toBe(8);
    expect(p.create?.opacity).toBe(0.5);
    expect(p.create?.inverted).toBe(true);
  });
  it("plans props ops on the selected existing mask", () => {
    const p = planMask(parseMaskIntent(
      "feather the mask by 12 and make it subtract"),
      { ...CTX, masks: EXISTING, selectedMaskId: "msk-1" });
    expect(p.ok).toBe(true);
    expect(p.targetMaskId).toBe("msk-1");
    expect(p.steps.map((s) => s.command)).toEqual(["mask.ops"]);
    expect(p.ops).toEqual([
      { op: "props.set", feather: 12, combine: "subtract" }]);
  });
  it("no mask + no create issues honestly", () => {
    const p = planMask(parseMaskIntent("feather the mask by 4"), CTX);
    expect(p.ok).toBe(false);
    expect(p.issues.some((x) => x.includes("no mask exists")))
      .toBe(true);
  });
  it("delete and duplicate are single-step plans on the target", () => {
    const d = planMask(parseMaskIntent("delete the mask"),
      { ...CTX, masks: EXISTING, selectedMaskId: "msk-2" });
    expect(d.steps.map((s) => s.command)).toEqual(["mask.delete"]);
    expect(d.targetMaskId).toBe("msk-2");
    const du = planMask(parseMaskIntent("duplicate the mask"),
      { ...CTX, masks: EXISTING, selectedMaskId: "msk-2" });
    expect(du.steps.map((s) => s.command)).toEqual(
      ["mask.duplicate"]);
  });
  it("reorder emits the full new membership", () => {
    const p = planMask(parseMaskIntent("move the mask up"),
      { ...CTX, masks: EXISTING, selectedMaskId: "msk-2" });
    expect(p.ok).toBe(true);
    expect(p.steps.map((s) => s.command)).toEqual(["mask.reorder"]);
    expect(p.reorder).toEqual(["msk-2", "msk-1"]);
  });
  it("'top of the stack' moves to position 0", () => {
    const p = planMask(parseMaskIntent(
      "bring the mask to top of the stack"),
      { ...CTX, masks: EXISTING, selectedMaskId: "msk-2" });
    expect(p.reorder?.[0]).toBe("msk-2");
  });
  it("animate-between emits bounding geometry keys", () => {
    const p = planMask(parseMaskIntent(
      "animate the mask geometry between frames 10 and 40"),
      { ...CTX, masks: EXISTING });
    expect(p.ok).toBe(true);
    const keys = p.ops.filter((o) => o.op === "key.add");
    expect(keys.map((k) => k.frame)).toEqual([10, 40]);
    expect(keys[0].interp).toBe("linear");
    expect(keys[1].interp).toBe("hold");
  });
  it("pin-correction requires a real evaluated shape", () => {
    const ok = planMask(parseMaskIntent("pin a correction at frame 9"),
      { ...CTX, masks: EXISTING });
    expect(ok.ok).toBe(true);
    expect(ok.ops[0].op).toBe("correct");
    expect(ok.ops[0].frame).toBe(9);
    const noEval = planMask(parseMaskIntent(
      "pin a correction at frame 9"),
      { ...CTX, masks: EXISTING, evalShape: null });
    expect(noEval.ok).toBe(false);
    expect(noEval.issues.some((x) =>
      x.includes("no evaluated geometry"))).toBe(true);
  });
  it("bind resolves a named same-source track", () => {
    const p = planMask(parseMaskIntent(
      "attach the mask to track 'hero'"),
      { ...CTX, masks: EXISTING, tracks: TRACKS });
    expect(p.ok).toBe(true);
    const b = p.ops.find((o) => o.op === "bind");
    expect(b?.track_id).toBe("trk-1");
    expect(b?.ref_frame).toBe(CTX.srcFrame);
  });
  it("bind to an unknown track name refuses", () => {
    const p = planMask(parseMaskIntent(
      "attach the mask to track 'nobody'"),
      { ...CTX, masks: EXISTING, tracks: TRACKS });
    expect(p.ok).toBe(false);
    expect(p.issues.some((x) => x.includes("no same-source track")))
      .toBe(true);
  });
  it("'the tracked target' resolves to the first same-source track", () => {
    const p = planMask(parseMaskIntent(
      "bind the mask to the track"),
      { ...CTX, masks: EXISTING, tracks: TRACKS });
    expect(p.ops.find((o) => o.op === "bind")?.track_id).toBe("trk-1");
  });
  it("lost policy maps to binding.update", () => {
    const p = planMask(parseMaskIntent(
      "hold the last valid transform when tracking is lost"),
      { ...CTX, masks: EXISTING });
    expect(p.ops).toEqual([
      { op: "binding.update", lost_policy: "hold_last" }]);
  });
  it("compound create + configure stays ordered", () => {
    const p = planMask(parseMaskIntent(
      "create a rect mask and enable it"), CTX);
    // create carries enabled already — no separate enable op
    expect(p.steps.map((s) => s.command)).toEqual(["mask.create"]);
  });
  it("empty action requests issue, never invent a step", () => {
    const p = planMask(parseMaskIntent("the mask"),
      { ...CTX, masks: EXISTING });
    expect(p.ok).toBe(false);
    expect(p.issues.some((x) => x.includes("nothing to do")))
      .toBe(true);
  });
});
