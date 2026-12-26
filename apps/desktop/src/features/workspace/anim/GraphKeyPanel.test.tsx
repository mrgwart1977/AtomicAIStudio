// AVEP-2-I2 — graph key inspector: identity/domain/origin, numeric
// frame+value editing, interpolation, per-side tangent mode + resolved
// slope/weight, unified/broken linking, easings, reset, guided controls
// and pending-vs-committed — every control stages governed ops.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { GraphKeyPanel } from "./GraphKeyPanel";
import type { AnimOp } from "./animBridge";

const TL = {
  id: "t1", fps_num: 24, fps_den: 1, tracks: [], crossfades: [],
} as unknown as TimelineDetail;

const CLIP = {
  id: "c1", timeline_id: "t1", track_id: "v1", start_frames: 0,
  in_frame: 0, src_frames: 48, src_fps_num: 24, src_fps_den: 1,
  animation: { version: 1, channels: [] as never[] },
} as unknown as TimelineClip;

const chan = (keys: object[], over: Partial<AnimChannelRow> = {}) => ({
  id: "ch-pos", param: "pos_x", time_domain: "clip_local",
  enabled: true, static_value: null, origin_tl_frames: 0,
  keys: keys as never,
  ...over,
} as AnimChannelRow);

const BEZ_KEYS = [
  { id: "k0", frame: 0, value: 0, interp: "bezier",
    curve: { out: { mode: "manual", s: 0.5, w: 0.25 } } },
  { id: "k1", frame: 24, value: 10, interp: "bezier",
    curve: {
      in: { mode: "manual", s: -0.25, w: 0.5 },
      out: { mode: "manual", s: 0, w: 1 / 3 } } },
  { id: "k2", frame: 48, value: 4, interp: "linear" },
];

let edits: { op: AnimOp; opts?: { stage?: boolean } }[];
let staged: { ops: AnimOp[]; label: string }[];
let issues: string[];

function mount(channel: AnimChannelRow, keyId: string,
               pending = false) {
  edits = []; staged = []; issues = [];
  const keyRow = channel.keys.find((k) => k.id === keyId)!;
  return render(createElement(GraphKeyPanel, {
    clip: CLIP, detail: TL, channel, keyRow, pending,
    busy: false,
    edit: (op: AnimOp, opts?: { stage?: boolean }) => {
      edits.push({ op, opts }); return Promise.resolve(); },
    stage: (ops: AnimOp[], label: string) => {
      staged.push({ ops, label }); },
    onIssue: (m: string) => { issues.push(m); },
  }));
}

describe("GraphKeyPanel — identity + numeric editing", () => {
  beforeEach(() => cleanup());

  it("shows key identity, domain, origin and resolved display coords",
    () => {
      const c = chan(BEZ_KEYS, { origin_tl_frames: 3 });
      mount(c, "k1");
      const p = screen.getByTestId("graph-key-panel");
      expect(p.textContent).toContain("pos_x");
      expect(p.textContent).toContain("k1");
      expect(p.textContent).toContain("clip-local");
      expect(p.textContent).toContain("origin +3f");
    });

  it("numeric frame+value apply stages a governed anim.move", () => {
    mount(chan(BEZ_KEYS), "k1");
    fireEvent.change(screen.getByLabelText("Graph keyframe frame"),
      { target: { value: "30" } });
    fireEvent.change(screen.getByLabelText("Graph keyframe value"),
      { target: { value: "12" } });
    fireEvent.click(screen.getByText("Apply…"));
    expect(edits).toHaveLength(1);
    expect(edits[0].op).toMatchObject({
      op: "anim.move", key_id: "k1", frame: 30,
      frame_domain: "channel", value: 12 });
  });

  it("a value-only apply stages anim.set via the staged path", () => {
    mount(chan(BEZ_KEYS), "k1");
    fireEvent.change(screen.getByLabelText("Graph keyframe value"),
      { target: { value: "8" } });
    fireEvent.click(screen.getByText("Apply…"));
    expect(edits[0].op).toMatchObject({
      op: "anim.set", key_id: "k1", value: 8 });
    expect(edits[0].opts?.stage).toBe(true);
  });

  it("out-of-bounds values are refused with an actionable issue", () => {
    mount(chan(BEZ_KEYS), "k1");
    fireEvent.change(screen.getByLabelText("Graph keyframe value"),
      { target: { value: "1e9" } });
    // pos_x is unbounded → use a bounded param instead
    cleanup();
    mount(chan([
      { id: "o0", frame: 0, value: 0.5, interp: "linear" },
      { id: "o1", frame: 24, value: 1, interp: "linear" },
    ], { param: "opacity", id: "ch-op" }), "o1");
    fireEvent.change(screen.getByLabelText("Graph keyframe value"),
      { target: { value: "2" } });
    fireEvent.click(screen.getByText("Apply…"));
    expect(issues.join(" ")).toMatch(/above maximum/);
    expect(edits).toEqual([]);
  });

  it("interp changes stage anim.interp", () => {
    mount(chan(BEZ_KEYS), "k1");
    fireEvent.change(
      screen.getByLabelText("Graph keyframe interpolation"),
      { target: { value: "ease_in_out" } });
    expect(edits[0].op).toMatchObject({
      op: "anim.interp", key_id: "k1", interp: "ease_in_out" });
  });

  it("a pending key is marked pending; committed values stay shown",
    () => {
      mount(chan(BEZ_KEYS), "k1", true);
      expect(screen.getByTestId("graph-key-panel").textContent)
        .toContain("pending proposal");
      // committed value shown, not a projected pending value
      const inp = screen.getByLabelText(
        "Graph keyframe value") as HTMLInputElement;
      expect(inp.value).toBe("10");
    });
});

describe("GraphKeyPanel — tangent controls", () => {
  beforeEach(() => cleanup());

  it("sides without a bezier segment explain themselves", () => {
    // k2's out side has no next segment at all
    mount(chan(BEZ_KEYS), "k2");
    const out = screen.getByTestId("tangent-out");
    expect(out.textContent).toMatch(/no bezier segment/);
    // k2's in side: k1.interp is "bezier" → shaped
    const inn = screen.getByTestId("tangent-in");
    expect(inn.textContent).not.toMatch(/no bezier segment/);
  });

  it("mode select on a derived side carries the resolved (s,w) so " +
     "the preview preserves shape", () => {
      // k0 has no in-curve — auto; but k0 is first so in has no segment.
      // Use k1 out side? k1.out is manual already. Build an auto key:
      const c = chan([
        { id: "k0", frame: 0, value: 0, interp: "bezier" },   // auto
        { id: "k1", frame: 24, value: 10, interp: "linear" },
      ]);
      mount(c, "k0");
      const sel = screen.getByLabelText("outgoing tangent mode");
      expect((sel as HTMLSelectElement).value).toBe("auto");
      fireEvent.change(sel, { target: { value: "manual" } });
      const out = edits[0].op.out as Record<string, unknown>;
      expect(out.mode).toBe("manual");
      // resolved auto slope (secant 10/24) + derived weight 1/3
      expect(out.s as number).toBeCloseTo(10 / 24, 6);
      expect(out.w as number).toBeCloseTo(1 / 3, 6);
    });

  it("numeric slope/weight stage a manual side spec; weight >1 is " +
     "refused before staging", () => {
      mount(chan(BEZ_KEYS), "k1");
      fireEvent.change(screen.getByLabelText("incoming tangent slope"),
        { target: { value: "0.75" } });
      fireEvent.change(screen.getByLabelText("incoming tangent weight"),
        { target: { value: "0.4" } });
      fireEvent.click(screen.getByLabelText("Set incoming tangent"));
      const inn = edits[0].op.in as Record<string, unknown>;
      expect(inn).toEqual({ mode: "manual", s: 0.75, w: 0.4 });

      fireEvent.change(screen.getByLabelText("incoming tangent weight"),
        { target: { value: "1.5" } });
      fireEvent.click(screen.getByLabelText("Set incoming tangent"));
      expect(issues.join(" ")).toMatch(/outside \[0,1\]/);
      expect(edits).toHaveLength(1); // refused, not staged
    });

  it("resolved vs authored values are both shown", () => {
    mount(chan(BEZ_KEYS), "k1");
    expect(screen.getByTestId("tangent-in").textContent)
      .toMatch(/resolved s=-0.2500 w=0.5000 \(authored\)/);
  });

  it("unify/break toggles the link on the canonical key", () => {
    mount(chan(BEZ_KEYS), "k1");
    const t = screen.getByTestId("link-toggle");
    expect(t.textContent).toMatch(/unify/);
    fireEvent.click(t);
    expect(edits[0].op).toMatchObject({
      op: "anim.curve", key_id: "k1", link: true });
  });

  it("broken↔unified state is read off the canonical key", () => {
    const c = chan([
      { id: "k0", frame: 0, value: 0, interp: "bezier",
        curve: {
          in: { mode: "unified", s: 0.5, w: 1 / 3 },
          out: { mode: "unified", s: 0.5, w: 1 / 3 } } },
      { id: "k1", frame: 24, value: 10, interp: "linear" },
    ]);
    mount(c, "k0");
    const t = screen.getByTestId("link-toggle");
    expect(t.textContent).toMatch(/break/);
    fireEvent.click(t);
    expect(edits[0].op).toMatchObject({ link: false });
  });

  it("easing choices stage anim.curve easing on the outgoing segment",
    () => {
      mount(chan(BEZ_KEYS), "k1");
      fireEvent.change(screen.getByLabelText(
        "Apply easing to outgoing segment"),
        { target: { value: "anticipation" } });
      expect(edits[0].op).toMatchObject({
        op: "anim.curve", key_id: "k1", easing: "anticipation" });
    });

  it("reset tangents stages the canonical reset action", () => {
    mount(chan(BEZ_KEYS), "k1");
    fireEvent.click(screen.getByText("reset tangents…"));
    expect(edits[0].op).toMatchObject({
      op: "anim.curve", key_id: "k1", reset: true });
  });
});

describe("GraphKeyPanel — guided controls + export boundary", () => {
  beforeEach(() => cleanup());

  it("guided row stages the same governed ops — no parallel model",
    () => {
      mount(chan(BEZ_KEYS), "k1");
      fireEvent.click(screen.getByText("Smooth motion"));
      expect(staged).toHaveLength(1);
      expect(staged[0].ops.map((o) => o.in || o.out)
        .map((s) => (s as Record<string, unknown>).mode))
        .toEqual(["auto", "auto"]);
      fireEvent.click(screen.getByText("Constant speed"));
      expect(staged[1].ops[0]).toMatchObject({
        op: "anim.interp", interp: "linear" });
      fireEvent.click(screen.getByText("Hold"));
      expect(staged[2].ops[0]).toMatchObject({
        op: "anim.interp", interp: "hold" });
    });

  it("a bezier key gets a governed convert-for-export control", () => {
    mount(chan(BEZ_KEYS), "k1");
    fireEvent.click(screen.getByTestId("convert-export"));
    expect(edits[0].op).toMatchObject({
      op: "anim.interp", key_id: "k1", interp: "ease_in_out" });
    expect(edits[0].opts?.stage).toBe(true);
  });

  it("disabled channels surface their state", () => {
    mount(chan(BEZ_KEYS, { enabled: false }), "k1");
    expect(screen.getByTestId("graph-key-panel").textContent)
      .toContain("channel disabled");
  });
});
