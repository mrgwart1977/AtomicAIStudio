// AVEP-2-I2-QM (R03) — graph-context assist planner: canonical context
// resolution (stale selection refused, pending marked not projected),
// per-selection governed actions, the bounded instruction grammar and
// value-edit bounds — all planning, never execution.
import { describe, expect, it } from "vitest";
import type { AnimChannelRow, TimelineClip } from "../../../api/types";
import {
  graphContext, graphValueAction, GRAPH_TRIGGER, parseGraphIntent,
  planGraphActions, transformGraphAction, type GraphSelRef,
} from "./graphAssist";

const CHAN: AnimChannelRow = {
  id: "ch-x", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: [
    { id: "k1", frame: 0, value: 0, interp: "bezier",
      curve: { out: { mode: "unified" } } },
    { id: "k2", frame: 12, value: 10, interp: "bezier",
      curve: { in: { mode: "unified" }, out: { mode: "unified" } } },
    { id: "k3", frame: 24, value: 20, interp: "hold" },
  ],
} as unknown as AnimChannelRow;

const CLIP = {
  id: "c1", start_frames: 0, in_frame: 0, src_fps_num: 24,
  src_fps_den: 1,
  animation: { version: 1, channels: [CHAN] },
} as unknown as TimelineClip;
const TL = { fps_num: 24, fps_den: 1 };

const SEL: GraphSelRef = {
  timelineId: "t1", clipId: "c1", channelId: "ch-x",
  keyId: "k2", param: "pos_x", count: 1,
};
const sel = (over: Partial<GraphSelRef> = {}): GraphSelRef =>
  ({ ...SEL, ...over });
const ctx = (s: GraphSelRef | null = SEL,
             pending: Record<string, unknown>[] = []) =>
  graphContext(CLIP, TL, s, pending);

describe("graphAssist — context resolution", () => {
  it("resolves the published selection to canonical identities", () => {
    const c = ctx()!;
    expect(c.channel.id).toBe("ch-x");
    expect(c.key.id).toBe("k2");
    expect(c.prev?.id).toBe("k1");
    expect(c.next?.id).toBe("k3");
    expect(c.frame).toBe(12);            // clip_local display frame
    expect(c.inSeg).toBe(true);          // prev (k1) is bezier
    expect(c.outSeg).toBe(true);         // k2 bezier with a next key
    expect(c.unified).toBe(true);
    expect(c.authoredCurve).toBe(true);
    expect(c.pending).toBe(false);
  });

  it("a stale selection resolves to null — never redirected", () => {
    expect(ctx(null)).toBeNull();
    expect(ctx(sel({ keyId: "gone" }))).toBeNull();
    expect(ctx(sel({ channelId: "gone" }))).toBeNull();
    expect(ctx(sel({ clipId: "other" }))).toBeNull();
  });

  it("a key under the shared pending proposal is marked pending", () => {
    const c = ctx(SEL, [
      { op: "anim.set", clip_id: "c1", key_id: "k2", value: 5 },
      { op: "anim.set", clip_id: "c1", key_id: "k3", value: 0 }]);
    expect(c!.pending).toBe(true);
    expect(ctx(sel({ keyId: "k1" }),
      [{ op: "anim.set", key_id: "k2" }])!.pending).toBe(false);
  });

  it("first/last keys report their true segment state", () => {
    const first = ctx(sel({ keyId: "k1" }))!;
    expect(first.inSeg).toBe(false);
    expect(first.outSeg).toBe(true);     // bezier + a next key
    const last = ctx(sel({ keyId: "k3" }))!;
    expect(last.inSeg).toBe(true);       // prev k2 is bezier
    expect(last.outSeg).toBe(false);
    expect(last.unified).toBe(false);
    expect(last.authoredCurve).toBe(false);
  });
});

describe("graphAssist — governed action planning", () => {
  const all1 = [{ channelId: "ch-x", keyId: "k2" }];

  it("offers the actions that apply to the actual key state", () => {
    const ids = planGraphActions(ctx()!, all1).map((a) => a.id);
    expect(ids).toContain("smooth");
    expect(ids).toContain("easing:ease_out");
    expect(ids).toContain("easing:anticipation");
    expect(ids).toContain("easing:ease_in");
    expect(ids).toContain("interp:linear");
    expect(ids).toContain("interp:hold");
    expect(ids).not.toContain("interp:bezier"); // already bezier
    expect(ids).toContain("link:false");        // unified → break
    expect(ids).toContain("reset");             // authored curve
    expect(ids).toContain("convert");           // bezier → export
    expect(ids).toContain("delete");
  });

  it("a hold key gets no bezier-only actions — honest applicability", () => {
    const ids = planGraphActions(
      ctx(sel({ keyId: "k3" }))!,
      [{ channelId: "ch-x", keyId: "k3" }]).map((a) => a.id);
    expect(ids).not.toContain("easing:ease_out");
    expect(ids).not.toContain("convert");
    expect(ids).toContain("easing:ease_in");    // incoming bezier side
    expect(ids).toContain("smooth");            // incoming side only
    expect(ids).not.toContain("link:false");    // no authored link
    expect(ids).toContain("interp:linear");
  });

  it("easing + tangent ops carry canonical key identities", () => {
    const c = ctx()!;
    const easing = planGraphActions(c, all1)
      .find((a) => a.id === "easing:ease_out")!;
    expect(easing.ops).toEqual([{ op: "anim.curve", clip_id: "c1",
      key_id: "k2", easing: "ease_out" }]);
    // ease_in lands on the INCOMING segment — the previous key's out
    const easeIn = planGraphActions(c, all1)
      .find((a) => a.id === "easing:ease_in")!;
    expect(easeIn.ops).toEqual([{ op: "anim.curve", clip_id: "c1",
      key_id: "k1", easing: "ease_in" }]);
    const smooth = planGraphActions(c, all1)
      .find((a) => a.id === "smooth")!;
    expect(smooth.ops).toEqual([{ op: "anim.curve", clip_id: "c1",
      key_id: "k2", in: { mode: "auto" }, out: { mode: "auto" } }]);
  });

  it("multi-key selection fans the same action over every key", () => {
    const all = [
      { channelId: "ch-x", keyId: "k1" },
      { channelId: "ch-x", keyId: "k2" }];
    const linear = planGraphActions(ctx()!, all)
      .find((a) => a.id === "interp:linear")!;
    expect(linear.ops.map((o) => o.key_id)).toEqual(["k1", "k2"]);
    const del = planGraphActions(ctx()!, all)
      .find((a) => a.id === "delete")!;
    expect(del.label).toMatch(/2 keys/);
    expect(del.ops.map((o) => o.key_id)).toEqual(["k1", "k2"]);
  });

  it("value edits respect the canonical parameter bounds", () => {
    const ok = graphValueAction(ctx()!, 42);
    expect(ok.ops).toEqual([{ op: "anim.set", clip_id: "c1",
      channel_id: "ch-x", key_id: "k2", value: 42 }]);
    // opacity is bounded 0..1 — select an opacity key to exercise it
    const opaChan = { ...CHAN, id: "ch-o", param: "opacity",
      keys: [{ id: "o1", frame: 4, value: 0.5, interp: "linear" }] };
    const opaClip = { ...CLIP, animation: {
      version: 1, channels: [opaChan] } } as unknown as TimelineClip;
    const oc = graphContext(opaClip, TL,
      sel({ channelId: "ch-o", keyId: "o1", param: "opacity" }), [])!;
    const bad = graphValueAction(oc, 3);
    expect(bad.ops).toEqual([]);
    expect(bad.why).toMatch(/maximum is 1/);
  });
});

describe("graphAssist — bounded instruction grammar", () => {
  it("trigger words route graph prompts — recipe words do not", () => {
    expect(GRAPH_TRIGGER.test("ease out of the selected key")).toBe(true);
    expect(GRAPH_TRIGGER.test("make the key linear")).toBe(true);
    expect(GRAPH_TRIGGER.test("unify tangents")).toBe(true);
    expect(GRAPH_TRIGGER.test("fade in over 3 seconds")).toBe(false);
  });

  it("parses the supported instructions to action ids", () => {
    const c = ctx()!;
    const cases: Array<[string, string | null]> = [
      ["ease out of the selected key", "easing:ease_out"],
      ["give it anticipation easing", "easing:anticipation"],
      ["make it linear", "interp:linear"],
      ["make the key hold", "interp:hold"],
      ["smooth the tangents", "smooth"],
      ["unify the tangents", "link:true"],
      ["break the tangent link", "link:false"],
      ["reset tangents", "reset"],
      ["convert the curve for export", "convert"],
      ["delete the selected key", "delete"],
      ["set the key to 5", "set-value"],
    ];
    for (const [text, id] of cases) {
      expect(parseGraphIntent(text, c).actionId, text).toBe(id);
    }
  });

  it("reports honest issues — leftovers, no supported, no selection", () => {
    const c = ctx()!;
    // bounded one-action grammar: the first supported instruction
    // wins; unrecognized words are reported, never ignored
    const extra = parseGraphIntent(
      "make the key linear and wiggle", c);
    expect(extra.actionId).toBe("interp:linear");
    expect(extra.issues.join(" ")).toMatch(/didn't understand.*wiggle/);
    const none = parseGraphIntent("frobulate the selection", c);
    expect(none.actionId).toBeNull();
    expect(none.issues.join(" ")).toMatch(/no supported graph/);
    expect(none.issues.join(" ")).toMatch(/didn't understand.*frobulate/);
    const noSel = parseGraphIntent("make the key linear", null);
    expect(noSel.issues.join(" ")).toMatch(/no graph keyframe/);
  });

  it("refuses easings on keys without a bezier segment", () => {
    const p = parseGraphIntent("ease out of the selected key",
      ctx(sel({ keyId: "k1" }))!);
    expect(p.actionId).toBe("easing:ease_out");
    expect(p.issues).toEqual([]);        // k1 has an outSeg
    const noSeg = parseGraphIntent("ease into the selected key",
      ctx(sel({ keyId: "k1" }))!);
    expect(noSeg.issues.join(" ")).toMatch(/no incoming bezier/);
  });
});

describe("AVEP-2-I3 — transform intents + resolution", () => {
  const all = [
    { channelId: "ch-x", keyId: "k1", param: "pos_x" },
    { channelId: "ch-x", keyId: "k2", param: "pos_x" },
    { channelId: "ch-x", keyId: "k3", param: "pos_x" },
  ];

  it("parses the bounded operation grammar", () => {
    const c = ctx()!;
    expect(parseGraphIntent(
      "reverse the selected keys", c).transform)
      .toEqual({ family: "reverse" });
    expect(parseGraphIntent(
      "stagger these channels by four frames", c).transform)
      .toEqual({ family: "stagger", interval: 4 });
    expect(parseGraphIntent(
      "distribute these keys evenly", c).transform)
      .toEqual({ family: "distribute" });
    expect(parseGraphIntent(
      "ripple subsequent keys by eight frames", c).transform)
      .toEqual({ family: "ripple", delta: 8 });
    expect(parseGraphIntent(
      "make this animation twice as fast", c).transform)
      .toEqual({ family: "scale", factor: 0.5 });
    expect(parseGraphIntent(
      "make it twice as slow", c).transform)
      .toEqual({ family: "scale", factor: 2 });
    expect(parseGraphIntent(
      "paste the copied keys at the playhead", c).transform?.family)
      .toBe("paste");
    expect(parseGraphIntent(
      "duplicate the selection by 12 frames", c).transform)
      .toEqual({ family: "paste", offset: 12 });
  });

  it("asks for missing parameters and refuses ambiguous mixes", () => {
    const c = ctx()!;
    const noNum = parseGraphIntent("stagger these channels", c);
    expect(noNum.transform).toBeUndefined();
    expect(noNum.issues.join(" ")).toMatch(/stagger needs an interval/);
    const mixed = parseGraphIntent(
      "reverse the keys and make them linear", c);
    expect(mixed.transform).toBeUndefined();
    expect(mixed.actionId).toBeNull();
    expect(mixed.issues.join(" ")).toMatch(/several different/);
    const two = parseGraphIntent("reverse and ripple by 4", c);
    expect(two.transform).toBeUndefined();
    expect(two.issues.join(" ")).toMatch(/several different/);
  });

  it("transformGraphAction pins canonical identities into one op", () => {
    const res = transformGraphAction(CLIP, TL, all,
      { family: "reverse" }, null, 12);
    expect(res.issues).toEqual([]);
    const op = res.action!.ops[0] as Record<string, unknown>;
    expect(op.op).toBe("anim.transform");
    expect(op.family).toBe("reverse");
    expect(op.targets).toEqual([
      { channel_id: "ch-x", key_ids: ["k1", "k2", "k3"] }]);
    const sc = transformGraphAction(CLIP, TL, all,
      { family: "scale", factor: 0.5 }, null, 12);
    expect((sc.action!.ops[0] as { factor: number }).factor).toBe(0.5);
    const rip = transformGraphAction(CLIP, TL, all,
      { family: "ripple", delta: -4 }, null, 12);
    expect((rip.action!.ops[0] as { delta: number }).delta).toBe(-4);
  });

  it("discloses absent selection/clipboard instead of redirecting", () => {
    const noSel = transformGraphAction(CLIP, TL, [],
      { family: "reverse" }, null, 12);
    expect(noSel.action).toBeNull();
    expect(noSel.issues.join(" ")).toMatch(/no keyframes are selected/);
    const noCb = transformGraphAction(CLIP, TL, all,
      { family: "paste" }, null, 12);
    expect(noCb.action).toBeNull();
    expect(noCb.issues.join(" ")).toMatch(/clipboard is empty/);
    const cb = { version: 1, key_count: 2,
      channels: [{ param: "pos_x", time_domain: "clip_local",
                   fps_num: 24, fps_den: 1, keys: [] }] };
    const pst = transformGraphAction(CLIP, TL, [],
      { family: "paste" }, cb as never, 12);
    expect(pst.action).not.toBeNull();
    const op = pst.action!.ops[0] as Record<string, unknown>;
    expect(op.at_frame).toBe(12);       // at the playhead
    expect(op.frame_domain).toBe("clip_local");
  });
});
