// AVEP-P1-I12 — composite plan ordering and canvas rasterization:
// track-position overlay order, canonical affine mapping, opacity,
// explicit refused placeholders, pending drawables.
import { describe, expect, it } from "vitest";
import type { TimelineClip, TimelineDetail, TimelineTrack } from "../../../api/types";
import {
  compositePlan, drawPlan, finalizeMatte, finalizeOp, previewCanvas,
  type Ctx2d, type DrawOp, type PixelCtx,
} from "./compositor";
import { admitTimeline } from "./mediaCaps";
import { transformMatrix } from "../anim/animEval";
import type { Drawable } from "./frameSource";

const TRACK = (id: string, over: Partial<TimelineTrack> = {}): TimelineTrack => ({
  id, project_id: "p", timeline_id: "t", kind: "video",
  name: id.toUpperCase(), position: 0,
  visible: true, locked: false, muted: false,
  gain_db: 0, solo: false,
  automation_json: "[]", automation_interp: "linear",
  created_at: "2026-01-01", ...over,
});

const CLIP = (id: string, over: Partial<TimelineClip> = {}): TimelineClip => ({
  id, project_id: "p", timeline_id: "t", track_id: "v1",
  start_frames: 0, position: 0,
  source_asset_id: "a", source_version_id: "v",
  source_sha256: "ab".repeat(32),
  in_frame: 0, out_frame: 72,
  src_frames: 72, src_fps_num: 24, src_fps_den: 1,
  src_duration_s: 3, src_has_audio: true, gain_db: 0,
  fade_in_units: 0, fade_in_curve: "linear",
  fade_out_units: 0, fade_out_curve: "linear",
  automation_json: "[]",
  shot_id: null, scene_id: null,
  created_at: "2026-01-01", ...over,
});

const DETAIL = (over: Partial<TimelineDetail> = {}): TimelineDetail => ({
  id: "t", project_id: "p", name: "Cut", description: "",
  fps_num: 24, fps_den: 1, status: "active", revision: 3,
  created_at: "2026-01-01", updated_at: "2026-01-01",
  tracks: [TRACK("v1")],
  clips: [CLIP("c0")],
  crossfades: [],
  total_duration_s: 3,
  undo_label: null, redo_label: null,
  ...over,
});

/** Recording 2d context — captures the call stream for assertions. */
function recCtx(w = 640, h = 360) {
  const calls: unknown[][] = [];
  const stack: [number, string | CanvasGradient | CanvasPattern][] = [];
  const ctx: Ctx2d & { calls: unknown[][] } = {
    calls,
    save: () => {
      calls.push(["save"]);
      stack.push([ctx.globalAlpha, ctx.fillStyle]);
    },
    restore: () => {
      calls.push(["restore"]);
      const s = stack.pop();
      if (s) [ctx.globalAlpha, ctx.fillStyle] = s;
    },
    transform: (...a: number[]) => calls.push(["transform", ...a]),
    drawImage: (...a: unknown[]) => calls.push(["drawImage", ...a]),
    fillRect: (...a: number[]) => calls.push(["fillRect", ...a]),
    globalAlpha: 1,
    fillStyle: "#000",
    canvas: { width: w, height: h },
  };
  return ctx;
}

const DRAWABLE = (w = 640, h = 360): Drawable =>
  ({ draw: {} as CanvasImageSource, w, h });

describe("previewCanvas", () => {
  it("is the max contributing source dims, even-rounded", () => {
    const d = DETAIL({
      clips: [CLIP("a"), CLIP("b", { track_id: "v1" })],
    });
    const cv = previewCanvas(d,
      (c) => c.id === "a" ? { w: 640, h: 360 } : { w: 1281, h: 721 });
    expect(cv).toEqual({ w: 1280, h: 720 });
  });
  it("skips hidden lanes and missing dims; defaults to 1280×720", () => {
    const d = DETAIL({
      tracks: [TRACK("v1", { visible: false })],
      clips: [CLIP("a")],
    });
    expect(previewCanvas(d, () => ({ w: 4000, h: 2000 })))
      .toEqual({ w: 1280, h: 720 });
  });
});

describe("compositePlan", () => {
  it("orders ops bottom→top by track position", () => {
    const d = DETAIL({
      tracks: [TRACK("v1", { position: 0 }),
               TRACK("v2", { position: 1 })],
      clips: [CLIP("bot", { track_id: "v1" }),
              CLIP("top", { track_id: "v2" })],
    });
    const ad = admitTimeline(d, {});
    const ops = compositePlan(d, ad, 5);
    // both clips refuse (no assets) but ORDER is still observable
    expect(ops.map((o) => o.clipId)).toEqual(["bot", "top"]);
  });
  it("excludes clips outside occupancy and on hidden lanes", () => {
    const d = DETAIL({
      tracks: [TRACK("v1"), TRACK("h", { visible: false })],
      clips: [CLIP("a"), CLIP("gone", { track_id: "h" }),
              CLIP("later", { start_frames: 50 })],
    });
    const ad = admitTimeline(d, {});
    const ops = compositePlan(d, ad, 10);
    expect(ops.map((o) => o.clipId)).toEqual(["a"]);
    expect(compositePlan(d, ad, 60)
      .map((o) => o.clipId)).toEqual(["a", "later"]);
  });
  it("refused clips emit explicit placeholder ops", () => {
    const d = DETAIL();
    const ad = admitTimeline(d, {}); // asset missing → refused
    const ops = compositePlan(d, ad, 0);
    expect(ops).toHaveLength(1);
    expect(ops[0].kind).toBe("refused");
  });
  it("AVEP-3-I1/I5 — enabled spatial binding: preview placeholder; "
     + "disabled is inert", () => {
    const bound = (enabled: boolean) => CLIP("s", {
      spatial: { version: 1, binding: {
        version: 1, id: "b1", clip_id: "s", path_id: "p1",
        enabled, mode: "parametric", direction: "forward",
        orientation: "none", orientation_offset_deg: 0,
        time_domain: "clip_local", origin_tl_frames: 0,
        static_progress: null, keys: [], revision: 1,
      } },
    });
    // enabled → explicit refused placeholder, never the pre-spatial
    // result drawn silently
    let d = DETAIL({ clips: [bound(true)] });
    let ops = compositePlan(d, admitTimeline(d, {}), 0);
    expect(ops[0].kind).toBe("refused");
    // disabled binding → inert: the normal refusal path applies (no
    // drawable here → still refused, but NOT by the spatial rule)
    d = DETAIL({ clips: [bound(false)] });
    ops = compositePlan(d, admitTimeline(d, {}), 0);
    expect(ops[0].kind).toBe("refused");
    // unbound → identical to a clip with no spatial state at all
    d = DETAIL({ clips: [CLIP("s", { spatial: null })] });
    ops = compositePlan(d, admitTimeline(d, {}), 0);
    expect(ops[0].kind).toBe("refused");
  });
  it("clip ops carry exact source mapping", () => {
    const d = DETAIL();
    const ad = admitTimeline(d, {});
    const ops = compositePlan(d, ad, 4);
    expect(ops[0].frameIdx).toBe(4);
    expect(ops[0].winHi).toBeCloseTo(5 / 24, 9);
  });
});

describe("finalizeOp", () => {
  it("fits, centres and applies the canonical affine", () => {
    const d = DETAIL();
    const c = CLIP("c", {
      animation: { version: 1, channels: [{
        id: "ch", param: "pos_x", time_domain: "clip_local",
        enabled: true, static_value: 10, origin_tl_frames: 0, keys: [],
      }] },
    });
    const d2 = DETAIL({ clips: [c] });
    const op: DrawOp = {
      clipId: "c", kind: "clip", frameIdx: 0,
      winLo: 0, winHi: 1 / 24, seekS: 0.5 / 24,
      matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
      bx: 0, by: 0, opacity: 1,
    };
    // 320×180 source into 640×360 canvas → aspect-fit scales ×2
    const f = finalizeOp(op, d2, c, { w: 640, h: 360 }, 320, 180, 0);
    expect(f.fittedW).toBe(640);
    expect(f.fittedH).toBe(360);
    expect(f.bx).toBe(0);
    expect(f.by).toBe(0);
    // canonical: T(bx,by)·transformMatrix — pos_x=10 shifts e by +10
    const t = transformMatrix(
      { pos_x: 10 }, 640, 360);
    expect(f.matrix[4]).toBeCloseTo(t[4], 9);
    expect(f.matrix[5]).toBeCloseTo(t[5], 9);
  });
});

describe("drawPlan", () => {
  it("draws bottom-up with transform + opacity; black base first", () => {
    const ctx = recCtx();
    const op: DrawOp = {
      clipId: "c", kind: "clip", frameIdx: 0,
      winLo: 0, winHi: 1, seekS: 0,
      matrix: [1, 0, 0, 1, 160, 90], fittedW: 320, fittedH: 180,
      bx: 160, by: 90, opacity: 0.5,
    };
    const r = drawPlan(ctx, [op], () => DRAWABLE(320, 180),
      { w: 640, h: 360 });
    expect(r.drawn).toEqual(["c"]);
    expect(ctx.calls[0]).toEqual(["save"]);
    expect(ctx.calls[1]).toEqual(["fillRect", 0, 0, 640, 360]);
    const tr = ctx.calls.find((c) => c[0] === "transform")!;
    expect(tr.slice(1)).toEqual([1, 0, 0, 1, 160, 90]);
    const di = ctx.calls.find((c) => c[0] === "drawImage")!;
    expect(di.slice(-4)).toEqual([0, 0, 320, 180]);
    expect(ctx.globalAlpha).toBe(1); // restored after op
  });
  it("missing drawables are 'pending', refused ops draw placeholders", () => {
    const ctx = recCtx();
    const ops: DrawOp[] = [
      { clipId: "gone", kind: "refused", frameIdx: 0,
        winLo: 0, winHi: 1, seekS: 0, matrix: [1, 0, 0, 1, 0, 0],
        fittedW: 0, fittedH: 0, bx: 0, by: 0, opacity: 1 },
      { clipId: "late", kind: "clip", frameIdx: 0,
        winLo: 0, winHi: 1, seekS: 0, matrix: [1, 0, 0, 1, 0, 0],
        fittedW: 10, fittedH: 10, bx: 0, by: 0, opacity: 1 },
    ];
    const r = drawPlan(ctx, ops, () => null, { w: 640, h: 360 });
    expect(r.refused).toEqual(["gone"]);
    expect(r.pending).toEqual(["late"]);
    expect(r.drawn).toEqual([]);
    // placeholder painted (several fillRects beyond the base)
    expect(ctx.calls.filter((c) => c[0] === "fillRect").length)
      .toBeGreaterThan(2);
  });
});

/* ── AVEP-4-I5 — blend modes, track mattes, inspection ──────────── */

const LAYER = (over: Partial<NonNullable<
    TimelineClip["composite"]>["layer"] & object> = {}) =>
  ({ version: 1, enabled: true, blend_mode: "normal" as const,
     locked: false,
     matte: { mode: "none" as const, source_clip_id: null },
     ...over });

const COMP = (layer: ReturnType<typeof LAYER> | null) =>
  ({ version: 1, layer });

const ASSET = (over: Partial<import("../../../api/types").Asset>
    = {}): import("../../../api/types").Asset => ({
  id: "a", project_id: "p", kind: "video", origin: "local",
  scope: "project", status: "ready", uri: "file:///x",
  name: "clip.mp4", byte_size: 1_000_000, sha256: "ab".repeat(32),
  current_version_id: "v",
  media_json: { probe: { ok: true, codec: "h264",
    width: 640, height: 360, fps: 24, frames: 72, vfr: false } },
  created_at: "2026-01-01", ...over,
});

/** Recording ctx + optional pixel access for the matte path. */
function recScratch(w = 640, h = 360, pixels = true) {
  const base = recCtx(w, h);
  const ctx = base as PixelCtx & { calls: unknown[][] };
  if (pixels) {
    ctx.getImageData = (_x, _y, iw, ih) => {
      ctx.calls.push(["getImageData", iw, ih]);
      return { data: new Uint8ClampedArray(iw * ih * 4),
               width: iw, height: ih };
    };
    ctx.putImageData = (img, x, y) => {
      ctx.calls.push(["putImageData", x, y]);
    };
  }
  return ctx;
}

describe("compositePlan — AVEP-4-I5 composite state", () => {
  it("emits blendMode only for an enabled non-normal layer", () => {
    const c = CLIP("top", { composite: COMP(
      LAYER({ blend_mode: "multiply" })) });
    const d = DETAIL({ clips: [c] });
    const ad = admitTimeline(d, { a: ASSET() });
    const ops = compositePlan(d, ad, 0);
    expect(ops[0].kind).toBe("clip");
    expect(ops[0].blendMode).toBe("multiply");
    // normal blend + disabled layer stay on the legacy path
    const n = DETAIL({ clips: [CLIP("x", { composite: COMP(
      LAYER()) })] });
    expect(compositePlan(n, admitTimeline(n, { a: ASSET() }), 0)[0]
      .blendMode).toBeUndefined();
    const off = DETAIL({ clips: [CLIP("y", { composite: COMP(
      LAYER({ enabled: false, blend_mode: "screen" })) })] });
    expect(compositePlan(off, admitTimeline(off, { a: ASSET() }), 0)[0]
      .blendMode).toBeUndefined();
  });

  it("resolves an active matte to its source frame at n — hidden "
     + "lanes still evaluate", () => {
    const d = DETAIL({
      tracks: [TRACK("v1", { position: 0 }),
               TRACK("h", { position: 1, visible: false })],
      clips: [
        CLIP("src", { track_id: "h" }),
        CLIP("lay", { track_id: "v1", composite: COMP(LAYER({
          matte: { mode: "alpha", source_clip_id: "src" } })) }),
      ],
    });
    const ops = compositePlan(d, admitTimeline(d, { a: ASSET() }), 4);
    const lay = ops.find((o) => o.clipId === "lay")!;
    expect(lay.kind).toBe("clip");
    expect(lay.matte?.mode).toBe("alpha");
    expect(lay.matte?.sourceClipId).toBe("src");
    expect(lay.matte?.present).toBe(true);
    expect(lay.matte?.frameIdx).toBe(4);
  });

  it("matte outside the source window contributes nothing "
     + "(present:false), not a refusal", () => {
    const d = DETAIL({
      tracks: [TRACK("v1"), TRACK("v2", { position: 1 })],
      clips: [
        CLIP("src", { track_id: "v2", start_frames: 40 }),
        CLIP("lay", { composite: COMP(LAYER({
          matte: { mode: "luma", source_clip_id: "src" } })) }),
      ],
    });
    const ops = compositePlan(d, admitTimeline(d, { a: ASSET() }), 10);
    const lay = ops.find((o) => o.clipId === "lay")!;
    expect(lay.kind).toBe("clip");
    expect(lay.matte?.present).toBe(false);
  });

  it("unresolvable or audio-lane matte sources refuse the op", () => {
    const d = DETAIL({
      tracks: [TRACK("v1"), TRACK("a1", { kind: "audio" })],
      clips: [
        CLIP("gone", { track_id: "a1" }),
        CLIP("lay", { composite: COMP(LAYER({
          matte: { mode: "alpha", source_clip_id: "gone" } })) }),
        CLIP("lay2", { track_id: "v1", composite: COMP(LAYER({
          matte: { mode: "alpha", source_clip_id: "missing" } })) }),
      ],
    });
    const ops = compositePlan(d, admitTimeline(d, { a: ASSET() }), 0);
    expect(ops.find((o) => o.clipId === "lay")!.kind).toBe("refused");
    expect(ops.find((o) => o.clipId === "lay2")!.kind).toBe("refused");
  });
});

describe("finalizeMatte", () => {
  it("computes the matte SOURCE's own canvas-space geometry", () => {
    const src = CLIP("src", {
      animation: { version: 1, channels: [{
        id: "ch", param: "pos_x", time_domain: "clip_local",
        enabled: true, static_value: 25, origin_tl_frames: 0,
        keys: [] }] } });
    const lay = CLIP("lay", { composite: COMP(LAYER({
      matte: { mode: "alpha", source_clip_id: "src" } })) });
    const d = DETAIL({ clips: [src, lay] });
    const op: DrawOp = {
      clipId: "lay", kind: "clip", frameIdx: 0,
      winLo: 0, winHi: 1 / 24, seekS: 0,
      matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
      bx: 0, by: 0, opacity: 1,
      matte: { mode: "alpha", sourceClipId: "src", present: true,
        frameIdx: 0, winLo: 0, winHi: 1 / 24, seekS: 0,
        matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
        bx: 0, by: 0 },
    };
    const f = finalizeMatte(op, d, src, { w: 640, h: 360 },
      320, 180, 0);
    expect(f.matte!.fittedW).toBe(640);
    expect(f.matte!.fittedH).toBe(360);
    // source's own pos_x=25 static lands in the matte matrix
    expect(f.matte!.matrix[4]).toBeCloseTo(25, 9);
  });
});

describe("drawPlan — AVEP-4-I5 blend / matte / inspect", () => {
  const op = (over: Partial<DrawOp> = {}): DrawOp => ({
    clipId: "c", kind: "clip", frameIdx: 0,
    winLo: 0, winHi: 1, seekS: 0,
    matrix: [1, 0, 0, 1, 0, 0], fittedW: 320, fittedH: 180,
    bx: 0, by: 0, opacity: 1, ...over });

  it("blend modes set the matching globalCompositeOperation", () => {
    const ctx = recCtx();
    drawPlan(ctx, [op({ blendMode: "multiply" })],
      () => DRAWABLE(), { w: 640, h: 360 });
    expect(ctx.globalCompositeOperation).toBe("multiply");
    const ctx2 = recCtx();
    drawPlan(ctx2, [op({ blendMode: "add" })],
      () => DRAWABLE(), { w: 640, h: 360 });
    expect(ctx2.globalCompositeOperation).toBe("lighter");
    const ctx3 = recCtx();
    drawPlan(ctx3, [op()],
      () => DRAWABLE(), { w: 640, h: 360 });
    expect(ctx3.globalCompositeOperation).toBe("source-over");
  });

  it("a present matte evaluates offscreen then composites under "
     + "the layer's blend", () => {
    const ctx = recCtx();
    const scrA = recScratch(), scrB = recScratch();
    const scrMade = [scrA, scrB];
    const calls: string[] = [];
    const scratch = (w: number, h: number) => {
      calls.push(`scratch ${w}x${h}`);
      return scrMade[calls.length - 1];
    };
    const forClip = (id: string) =>
      id === "src" ? DRAWABLE(100, 100) : null;
    const r = drawPlan(ctx, [op({
      blendMode: "screen",
      matte: { mode: "alpha", sourceClipId: "src", present: true,
        frameIdx: 0, winLo: 0, winHi: 1, seekS: 0,
        matrix: [1, 0, 0, 1, 0, 0], fittedW: 100, fittedH: 100,
        bx: 0, by: 0 },
    })], () => DRAWABLE(), { w: 640, h: 360 },
      { scratch, drawableForClip: forClip });
    expect(r.drawn).toEqual(["c"]);
    // the LAYER surface got destination-in before the final composite
    expect(scrA.globalCompositeOperation).toBe("destination-in");
    expect(ctx.globalCompositeOperation).toBe("screen");
    expect(calls.length).toBe(2);
  });

  it("absent-present matte draws nothing but counts as evaluated", () => {
    const ctx = recCtx();
    const r = drawPlan(ctx, [op({
      matte: { mode: "alpha", sourceClipId: "src", present: false,
        frameIdx: 0, winLo: 0, winHi: 1, seekS: 0,
        matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
        bx: 0, by: 0 },
    })], () => DRAWABLE(), { w: 640, h: 360 });
    expect(r.drawn).toEqual(["c"]);
    expect(ctx.calls.filter((c) => c[0] === "drawImage")).toEqual([]);
  });

  it("matte without a scratch surface or source drawable is pending", () => {
    const ctx = recCtx();
    const mOp = op({
      matte: { mode: "luma", sourceClipId: "src", present: true,
        frameIdx: 0, winLo: 0, winHi: 1, seekS: 0,
        matrix: [1, 0, 0, 1, 0, 0], fittedW: 10, fittedH: 10,
        bx: 0, by: 0 },
    });
    let r = drawPlan(ctx, [mOp], () => DRAWABLE(),
      { w: 640, h: 360 }); // no opts at all
    expect(r.pending).toEqual(["c"]);
    r = drawPlan(recCtx(), [mOp], () => DRAWABLE(), { w: 640, h: 360 },
      { scratch: () => recScratch(640, 360, false),
        drawableForClip: () => DRAWABLE() });
    expect(r.pending).toEqual(["c"]);
    expect(r.note).toContain("pixel access");
  });

  it("luma mattes convert per-pixel (BT.601) before destination-in", () => {
    const ctx = recCtx();
    const scrA = recScratch(), scrB = recScratch();
    let i = 0;
    const scratch = () => [scrA, scrB][i++];
    // fill the matte surface's pixels: one pixel rgb(255,0,0) → luma 76
    const img = { data: new Uint8ClampedArray(640 * 360 * 4),
                width: 640, height: 360 };
    img.data[0] = 255;
    scrB.getImageData = (_x, _y, w, h) => {
      scrB.calls.push(["getImageData"]);
      return img;
    };
    const r = drawPlan(ctx, [op({
      matte: { mode: "luma", sourceClipId: "src", present: true,
        frameIdx: 0, winLo: 0, winHi: 1, seekS: 0,
        matrix: [1, 0, 0, 1, 0, 0], fittedW: 10, fittedH: 10,
        bx: 0, by: 0 },
    })], () => DRAWABLE(), { w: 640, h: 360 },
      { scratch, drawableForClip: () => DRAWABLE() });
    expect(r.drawn).toEqual(["c"]);
    // luma(255,0,0) = 76 → matte alpha for px0
    expect(img.data[3]).toBe(76);
    expect(img.data[0]).toBe(76);
    expect(scrA.globalCompositeOperation).toBe("destination-in");
  });

  it("inspection: original draws only the inspected layer unblended", () => {
    const ctx = recCtx();
    const r = drawPlan(ctx, [
      op({ clipId: "a" }),
      op({ clipId: "b", blendMode: "multiply" }),
    ], () => DRAWABLE(), { w: 640, h: 360 },
      { inspect: { mode: "original", clipId: "b" } });
    expect(r.drawn).toEqual(["b"]);
    expect(ctx.globalCompositeOperation).toBeUndefined();
  });

  it("inspection: solo filters non-soloed layers", () => {
    const ctx = recCtx();
    const r = drawPlan(ctx, [op({ clipId: "a" }), op({ clipId: "b" })],
      () => DRAWABLE(), { w: 640, h: 360 },
      { solo: new Set(["b"]) });
    expect(r.drawn).toEqual(["b"]);
  });

  it("inspection: matte view renders the matte as luminance", () => {
    const ctx = recCtx();
    const scr = recScratch();
    const r = drawPlan(ctx, [op({
      matte: { mode: "alpha_inv", sourceClipId: "src", present: true,
        frameIdx: 0, winLo: 0, winHi: 1, seekS: 0,
        matrix: [1, 0, 0, 1, 0, 0], fittedW: 10, fittedH: 10,
        bx: 0, by: 0 },
    })], () => DRAWABLE(), { w: 640, h: 360 },
      { scratch: () => scr, drawableForClip: () => DRAWABLE(),
        inspect: { mode: "matte", clipId: "c" } });
    expect(r.drawn).toEqual(["c"]);
    // matte surface pixels read + written (inverted alpha → luma)
    expect(scr.calls.some((c) => c[0] === "getImageData")).toBe(true);
    expect(scr.calls.some((c) => c[0] === "putImageData")).toBe(true);
    // the matte view draws the scratch surface to the main ctx
    expect(ctx.calls.some((c) => c[0] === "drawImage")).toBe(true);
  });

  it("inspection: matte view without a bound matte says so honestly", () => {
    const ctx = recCtx();
    const r = drawPlan(ctx, [op()], () => DRAWABLE(),
      { w: 640, h: 360 },
      { inspect: { mode: "matte", clipId: "c" } });
    expect(r.note).toContain("no matte binding");
  });
});
