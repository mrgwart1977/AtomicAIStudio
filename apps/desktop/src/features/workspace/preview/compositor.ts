/**
 * AVEP-P1-I12 — the interactive composite.
 *
 * `compositePlan` is pure: committed detail + output frame → ordered
 * draw operations mirroring the export's overlay chain (track position
 * ascending = bottom→top; each clip windows on [start, occ_end); every
 * clip is aspect-fitted to the canvas then carried through the canonical
 * transform). `drawPlan` applies it to a CanvasRenderingContext2D — the
 * rasterization is approximate (canvas), the geometry is canonical.
 */
import type {
  CompositeBlendMode, CompositeMatteMode, TimelineClip,
  TimelineDetail,
} from "../../../api/types";
import type { TimelineAdmission } from "./mediaCaps";
import {
  clipMatrix, clipPresentsAt, clipTransformAt, fitDims,
  sourceMapping, type Matrix,
} from "./frameMap";
import type { Drawable } from "./frameSource";

export interface CanvasSize { w: number; h: number }

/** Canvas for the preview composite — 'source'-profile semantics:
 * max contributing source dims, even-rounded (mirrors
 * composite_canvas(profile='source')). */
export function previewCanvas(
  detail: TimelineDetail,
  dimsOf: (clip: TimelineClip) => { w: number; h: number } | null,
): CanvasSize {
  let w = 0, h = 0;
  for (const c of detail.clips) {
    const t = detail.tracks.find((x) => x.id === c.track_id);
    if (!t || !t.visible || t.kind === "audio") continue;
    const d = dimsOf(c);
    if (!d) continue;
    w = Math.max(w, d.w); h = Math.max(h, d.h);
  }
  if (!w || !h) { w = 1280; h = 720; }
  return { w: Math.max(2, w - (w % 2)), h: Math.max(2, h - (h % 2)) };
}

/** AVEP-4-I5 — a committed track matte the layer samples at n. The
 * source's CANVAS-SPACE evaluation supplies the mask (post its own
 * temporal/transform evaluation, pre its own matte — mirrors
 * timeline_export's matte evaluation). `present:false` means the
 * source holds no frame at n — the matte is fully transparent and
 * the layer contributes nothing there. Geometry is filled by
 * finalizeMatte once the source's dims are known. */
export interface MatteSpec {
  mode: Exclude<CompositeMatteMode, "none">;
  sourceClipId: string;
  present: boolean;
  frameIdx: number;
  winLo: number;
  winHi: number;
  seekS: number;
  matrix: Matrix;
  fittedW: number;
  fittedH: number;
  bx: number;
  by: number;
}

export interface DrawOp {
  clipId: string;
  kind: "clip" | "refused";
  /** Source frame index the op needs (video sources). */
  frameIdx: number;
  winLo: number;
  winHi: number;
  /** seekS for the static path (mid-frame). */
  seekS: number;
  /** Canvas-space affine [a,b,c,d,e,f] for the fitted rect. */
  matrix: Matrix;
  fittedW: number;
  fittedH: number;
  bx: number;
  by: number;
  opacity: number;
  /** AVEP-4-I5 — committed blend mode (undefined/absent = normal —
   * the legacy overlay path's source-over). Disabled/absent layers
   * never carry one. */
  blendMode?: CompositeBlendMode;
  /** AVEP-4-I5 — committed track matte (active layers only). */
  matte?: MatteSpec | null;
}

/** composite/v1 blend → Canvas2D globalCompositeOperation. Canvas2D
 * implements all eight W3C separable blend modes natively (`add` is
 * `lighter` there — additive source-over). Rasterization stays
 * approximate; the blend selection itself is canonical. */
export const BLEND_TO_GCO: Record<CompositeBlendMode, string> = {
  normal: "source-over",
  multiply: "multiply",
  screen: "screen",
  overlay: "overlay",
  darken: "darken",
  lighten: "lighten",
  add: "lighter",
  difference: "difference",
};

/** Ordered draw ops at output frame n — bottom→top. Refused clips get
 * a 'refused' op (explicit placeholder — never silently omitted). */
export function compositePlan(
  detail: TimelineDetail, admission: TimelineAdmission, n: number,
): DrawOp[] {
  const entries = detail.clips
    .filter((c) => clipPresentsAt(c,
      detail.tracks.find((t) => t.id === c.track_id), detail, n))
    .map((c) => ({
      c,
      pos: detail.tracks.find((t) => t.id === c.track_id)!.position,
    }))
    .sort((a, b) => a.pos - b.pos
      || a.c.start_frames - b.c.start_frames);
  const ops: DrawOp[] = [];
  for (const { c } of entries) {
    const ad = admission.byClip[c.id];
    const map = sourceMapping(c, detail, n)!;
    const base = {
      clipId: c.id, frameIdx: map.frameIdx,
      winLo: map.winLo, winHi: map.winHi, seekS: map.seekS,
      bx: 0, by: 0, fittedW: 0, fittedH: 0,
      matrix: [1, 0, 0, 1, 0, 0] as Matrix, opacity: 1,
    };
    if (!ad || ad.mode === "refused"
        // AVEP-3-I1/I5 — a committed ENABLED spatial binding renders
        // in the FFmpeg export; live preview still draws the honest
        // placeholder (preview-side motion composition is out of I5
        // scope). Never silently drawn as the pre-spatial result.
        || (c.spatial?.binding?.enabled ?? false)) {
      ops.push({ ...base, kind: "refused" });
      continue;
    }
    const cf = n - c.start_frames;
    const params = clipTransformAt(c.animation, cf, {
      inFrame: c.in_frame,
      rateNum: c.src_fps_num * detail.fps_den,
      rateDen: c.src_fps_den * detail.fps_num,
    });
    /* AVEP-4-I5 — committed composite/v1 state. A disabled or absent
     * layer is inert (legacy source-over draw — no blendMode/matte).
     * An enabled matte resolves its source's frame at n the same way
     * the export does — occupancy, not lane visibility (hidden lanes
     * are the matte-source idiom). An unresolvable source is the
     * committed invalid state admission refuses — the honest local
     * presentation is the refused placeholder, never a silently
     * un-matted layer. */
    const layer = c.composite?.layer ?? null;
    const active = !!layer && layer.enabled !== false;
    let matte: MatteSpec | null = null;
    if (active && layer!.matte && layer!.matte.mode !== "none"
        && layer!.matte.source_clip_id) {
      const mode = layer!.matte.mode;
      const srcId = layer!.matte.source_clip_id;
      const src = detail.clips.find((x) => x.id === srcId);
      const srcTrack = src
        ? detail.tracks.find((t) => t.id === src.track_id) : undefined;
      const smap = src && srcTrack && srcTrack.kind !== "audio"
        ? sourceMapping(src, detail, n) : null;
      if (!src || !srcTrack || srcTrack.kind === "audio") {
        ops.push({ ...base, kind: "refused" });
        continue;
      }
      matte = {
        mode, sourceClipId: src.id, present: !!smap,
        frameIdx: smap?.frameIdx ?? 0,
        winLo: smap?.winLo ?? 0, winHi: smap?.winHi ?? 0,
        seekS: smap?.seekS ?? 0,
        matrix: [1, 0, 0, 1, 0, 0],
        fittedW: 0, fittedH: 0, bx: 0, by: 0,
      };
    }
    ops.push({ ...base, kind: "clip", opacity: params.opacity ?? 1,
      ...(active && layer!.blend_mode !== "normal"
        ? { blendMode: layer!.blend_mode } : {}),
      ...(matte ? { matte } : {}),
      // fitted dims + bx/by filled once dims are known (drawPlan).
      // matrix is rebuilt there with real fw/fh.
    });
  }
  return ops;
}

/** Per-op geometry finalization once source dims are known (dims arrive
 * with the decoded drawable). */
export function finalizeOp(
  op: DrawOp, detail: TimelineDetail, clip: TimelineClip,
  canvas: CanvasSize, srcW: number, srcH: number, n: number,
): DrawOp {
  const [fw, fh] = fitDims(srcW, srcH, canvas.w, canvas.h);
  if (fw < 1 || fh < 1) return op;
  const bx = (canvas.w - fw) / 2, by = (canvas.h - fh) / 2;
  const cf = n - clip.start_frames;
  const params = clipTransformAt(clip.animation, cf, {
    inFrame: clip.in_frame,
    rateNum: clip.src_fps_num * detail.fps_den,
    rateDen: clip.src_fps_den * detail.fps_num,
  });
  return {
    ...op, fittedW: fw, fittedH: fh, bx, by,
    opacity: params.opacity ?? 1,
    matrix: clipMatrix(params, fw, fh, bx, by),
  };
}

/** AVEP-4-I5 — canvas-space geometry for the matte source at n,
 * computed once its dims are known (the matte samples the source's
 * evaluated canvas-space stream — its own fit + transform at n,
 * never the matted layer's). */
export function finalizeMatte(
  op: DrawOp, detail: TimelineDetail, srcClip: TimelineClip,
  canvas: CanvasSize, srcW: number, srcH: number, n: number,
): DrawOp {
  const m = op.matte;
  if (!m || !m.present) return op;
  const [fw, fh] = fitDims(srcW, srcH, canvas.w, canvas.h);
  if (fw < 1 || fh < 1) {
    return { ...op, matte: { ...m, present: false } };
  }
  const bx = (canvas.w - fw) / 2, by = (canvas.h - fh) / 2;
  const cf = n - srcClip.start_frames;
  const params = clipTransformAt(srcClip.animation, cf, {
    inFrame: srcClip.in_frame,
    rateNum: srcClip.src_fps_num * detail.fps_den,
    rateDen: srcClip.src_fps_den * detail.fps_num,
  });
  return {
    ...op,
    matte: { ...m, fittedW: fw, fittedH: fh, bx, by,
             matrix: clipMatrix(params, fw, fh, bx, by) },
  };
}

/** Minimal ctx surface — recordable in tests. */
export interface Ctx2d {
  save(): void; restore(): void;
  transform(a: number, b: number, c: number, d: number,
            e: number, f: number): void;
  drawImage(src: CanvasImageSource, sx: number, sy: number,
            sw: number, sh: number, dx: number, dy: number,
            dw: number, dh: number): void;
  fillRect(x: number, y: number, w: number, h: number): void;
  globalAlpha: number;
  fillStyle: string | CanvasGradient | CanvasPattern;
  /** AVEP-4-I5 — blend compositing. Optional on the interface so
   * existing recording stubs stay valid; production contexts carry
   * the real property. */
  globalCompositeOperation?: string;
  canvas: { width: number; height: number };
}

/** Pixel access on a scratch surface — the luma/alpha-inspection
 * paths need real per-pixel reads. Absent on non-canvas stubs: the
 * callers then report the op pending honestly, never approximate a
 * matte they cannot evaluate. */
export interface PixelCtx extends Ctx2d {
  getImageData?(x: number, y: number, w: number, h: number):
    { data: Uint8ClampedArray; width: number; height: number };
  putImageData?(img: { data: Uint8ClampedArray; width: number;
                       height: number }, x: number, y: number): void;
}

/** AVEP-4-I5 — draw options. `scratch` supplies offscreen contexts
 * for matte evaluation (a real 2d context in production, a recording
 * stub in tests); `drawableForClip` resolves matte-source frames
 * (the drawables map is keyed by clip id — `drawableOf` resolves the
 * layer's own op only). `inspect` selects one layer's view:
 *   original — the layer's own evaluated frame, no blend/matte
 *   alpha    — the layer's effective alpha plane (post-matte) as
 *              luminance on black
 *   matte    — the matte image the layer samples, as luminance */
export interface DrawOpts {
  scratch?: (w: number, h: number) => PixelCtx | null;
  drawableForClip?: (clipId: string) => Drawable | null;
  inspect?: { mode: "original" | "alpha" | "matte"; clipId: string };
  /** AVEP-4-I5 — inspection-only solo: when non-empty, only soloed
   * layers draw. Presentation state only — never a committed
   * visibility change (lane visibility stays the track's). */
  solo?: ReadonlySet<string>;
}

export interface DrawResult {
  drawn: string[];
  refused: string[];
  pending: string[];   // ops whose drawable wasn't ready
  /** honest inspection note (e.g. 'no matte bound', 'pixel access
   * unavailable') — surfaces display it verbatim. */
  note?: string;
}

/** BT.601 luma — the contract's declared matte luminance
 * (timeline_export `format=gray` is the same conversion). */
const luma601 = (r: number, g: number, b: number) =>
  Math.min(255, Math.round(0.299 * r + 0.587 * g + 0.114 * b));

/** Render `img` (alpha carried in .data) as luminance onto `dst` —
 * every channel = alpha, alpha = opaque. Mutates `img` in place. */
function alphaToLuma(img: { data: Uint8ClampedArray }): void {
  const d = img.data;
  for (let i = 0; i < d.length; i += 4) {
    const a = d[i + 3];
    d[i] = a; d[i + 1] = a; d[i + 2] = a; d[i + 3] = 255;
  }
}

/** Convert the scratch surface's pixels per the matte mode: alpha →
 * keep alpha; alpha_inv → 1−alpha; luma → alpha=BT.601(rgb); luma_inv
 * → alpha=255−BT.601(rgb). Requires getImageData/putImageData. */
function matteToAlpha(mat: PixelCtx, w: number, h: number,
                      mode: MatteSpec["mode"]): boolean {
  if (!mat.getImageData || !mat.putImageData) return false;
  const img = mat.getImageData(0, 0, w, h);
  const d = img.data;
  for (let i = 0; i < d.length; i += 4) {
    const a = mode === "luma" || mode === "luma_inv"
      ? luma601(d[i], d[i + 1], d[i + 2])
      : d[i + 3];
    const v = mode === "alpha_inv" || mode === "luma_inv"
      ? 255 - a : a;
    d[i] = v; d[i + 1] = v; d[i + 2] = v; d[i + 3] = v;
  }
  mat.putImageData(img, 0, 0);
  return true;
}

/** Draw the matte source's canvas-space image into a scratch ctx —
 * the source's own fit + transform at n (evaluated matte, never the
 * layer's geometry). Returns false when the surface can't be built. */
function drawMatteSource(
  mat: PixelCtx, src: CanvasImageSource, sw: number, sh: number,
  m: MatteSpec,
): void {
  mat.save();
  mat.globalAlpha = 1;
  const [a, b, c2, d2, e, f] = m.matrix;
  mat.transform(a, b, c2, d2, e, f);
  mat.drawImage(src, 0, 0, sw, sh, 0, 0, m.fittedW, m.fittedH);
  mat.restore();
}

/** Evaluate `op`'s matte into `lay` (the layer already drawn): draw
 * the matte source, convert to the mode's alpha, destination-in.
 * Returns "ok" | "pending-src" | "no-pixels". */
function applyMatte(
  lay: PixelCtx, op: DrawOp, canvas: CanvasSize,
  opts: DrawOpts,
): "ok" | "pending-src" | "no-pixels" {
  const m = op.matte!;
  const matSrc = opts.drawableForClip?.(m.sourceClipId) ?? null;
  if (!matSrc || !matSrc.draw) return "pending-src";
  const mat = opts.scratch?.(canvas.w, canvas.h);
  if (!mat) return "no-pixels";
  drawMatteSource(mat, matSrc.draw, matSrc.w, matSrc.h, m);
  /* alpha needs no pixel pass — destination-in samples the source
   * alpha verbatim. The inverted/luma modes convert per-pixel. */
  if (m.mode !== "alpha"
      && !matteToAlpha(mat, canvas.w, canvas.h, m.mode)) {
    return "no-pixels";
  }
  lay.globalCompositeOperation = "destination-in";
  lay.drawImage(mat.canvas as unknown as CanvasImageSource,
    0, 0, canvas.w, canvas.h, 0, 0, canvas.w, canvas.h);
  return "ok";
}

/** Draw one frame: black base, then ops bottom→top. Missing drawables
 * list as 'pending' (state surfaces decide whether to badge).
 *
 * AVEP-4-I5 — a layer with a committed blend mode draws under the
 * matching globalCompositeOperation (the W3C separable modes Canvas2D
 * implements natively); a matted layer evaluates offscreen — layer,
 * then destination-in against the matte source's canvas-space frame
 * — then composites under its blend. Blend/matte rasterization is
 * approximate canvas work; selection and geometry stay canonical.
 * Ops under an inspection mode draw only the inspected layer in the
 * requested view. */
export function drawPlan(
  ctx: Ctx2d, ops: DrawOp[],
  drawableOf: (op: DrawOp) => Drawable | null,
  canvas: CanvasSize,
  opts?: DrawOpts,
): DrawResult {
  const res: DrawResult = { drawn: [], refused: [], pending: [] };
  const inspect = opts?.inspect;
  ctx.save();
  ctx.globalAlpha = 1; ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, canvas.w, canvas.h);
  if (inspect?.mode === "matte") {
    res.note = "the inspected layer carries no matte binding";
  }
  const solo = opts?.solo;
  for (const op of ops) {
    if (inspect && op.clipId !== inspect.clipId) continue;
    if (solo && solo.size > 0 && !solo.has(op.clipId)) continue;
    if (op.kind === "refused") {
      if (inspect) { res.refused.push(op.clipId); continue; }
      res.refused.push(op.clipId);
      ctx.save();
      ctx.globalAlpha = 1;
      ctx.fillStyle = "#202430";
      ctx.fillRect(canvas.w * 0.05, canvas.h * 0.05,
        canvas.w * 0.9, canvas.h * 0.9);
      ctx.fillStyle = "#c0392b";
      const s = Math.max(8, canvas.h * 0.06);
      for (let x = -canvas.h; x < canvas.w; x += s * 2) {
        ctx.fillRect(x + canvas.w * 0.05, canvas.h * 0.05, s, s * 0.4);
        ctx.fillRect(x + canvas.w * 0.05 + s,
          canvas.h * 0.95 - s * 0.4, s, s * 0.4);
      }
      ctx.restore();
      continue;
    }
    /* a matte whose source holds no frame at n is fully transparent —
     * the layer contributes nothing (evaluated, not pending). */
    if (op.matte && !op.matte.present && inspect?.mode !== "original"
        && inspect?.mode !== "matte") {
      res.drawn.push(op.clipId);
      continue;
    }
    const d = drawableOf(op);
    if (!d || !d.draw) { res.pending.push(op.clipId); continue; }

    if (inspect?.mode === "original") {
      ctx.save();
      ctx.globalAlpha = Math.max(0, Math.min(1, op.opacity));
      const [a, b, c2, d2, e, f] = op.matrix;
      ctx.transform(a, b, c2, d2, e, f);
      ctx.drawImage(d.draw, 0, 0, d.w, d.h,
        0, 0, op.fittedW, op.fittedH);
      ctx.restore();
      res.drawn.push(op.clipId);
      continue;
    }
    if (inspect?.mode === "matte") {
      const m = op.matte;
      if (!m) { res.drawn.push(op.clipId); continue; }
      if (!m.present) {
        res.note = "the matte source presents no frame at this " +
          "time — the matte is empty here";
        res.drawn.push(op.clipId);
        continue;
      }
      const matSrc = opts?.drawableForClip?.(m.sourceClipId) ?? null;
      if (!matSrc || !matSrc.draw) {
        res.pending.push(op.clipId); continue;
      }
      const mat = opts?.scratch?.(canvas.w, canvas.h);
      if (!mat || !mat.getImageData || !mat.putImageData) {
        res.pending.push(op.clipId);
        res.note = "matte inspection needs pixel access — unavailable";
        continue;
      }
      res.note = undefined;
      drawMatteSource(mat, matSrc.draw, matSrc.w, matSrc.h, m);
      const img = mat.getImageData(0, 0, canvas.w, canvas.h);
      const px = img.data;
      const lumaMode = m.mode === "luma" || m.mode === "luma_inv";
      const inv = m.mode === "alpha_inv" || m.mode === "luma_inv";
      for (let i = 0; i < px.length; i += 4) {
        const base = lumaMode
          ? luma601(px[i], px[i + 1], px[i + 2]) : px[i + 3];
        const v = inv ? 255 - base : base;
        px[i] = v; px[i + 1] = v; px[i + 2] = v; px[i + 3] = 255;
      }
      mat.putImageData(img, 0, 0);
      ctx.save();
      ctx.globalAlpha = 1;
      ctx.drawImage(mat.canvas as unknown as CanvasImageSource,
        0, 0, canvas.w, canvas.h, 0, 0, canvas.w, canvas.h);
      ctx.restore();
      res.drawn.push(op.clipId);
      continue;
    }

    const needsOff = !!op.matte || inspect?.mode === "alpha";
    if (!needsOff) {
      ctx.save();
      ctx.globalAlpha = Math.max(0, Math.min(1, op.opacity));
      ctx.globalCompositeOperation =
        BLEND_TO_GCO[op.blendMode ?? "normal"];
      const [a, b, c2, d2, e, f] = op.matrix;
      ctx.transform(a, b, c2, d2, e, f);
      ctx.drawImage(d.draw, 0, 0, d.w, d.h,
        0, 0, op.fittedW, op.fittedH);
      ctx.restore();
      res.drawn.push(op.clipId);
      continue;
    }

    /* offscreen path — the layer (and its matte) evaluate into a
     * scratch surface, then composite under the blend mode. Without
     * a scratch factory the op is pending, never silently unblended. */
    const lay = opts?.scratch?.(canvas.w, canvas.h);
    if (!lay) {
      res.pending.push(op.clipId);
      if (!res.note) res.note =
        "blend/matte evaluation needs an offscreen surface — " +
        "unavailable";
      continue;
    }
    lay.save();
    lay.globalAlpha = Math.max(0, Math.min(1, op.opacity));
    const [a, b, c2, d2, e, f] = op.matrix;
    lay.transform(a, b, c2, d2, e, f);
    lay.drawImage(d.draw, 0, 0, d.w, d.h,
      0, 0, op.fittedW, op.fittedH);
    lay.restore();
    if (op.matte) {
      const r = applyMatte(lay, op, canvas, opts!);
      if (r === "pending-src") { res.pending.push(op.clipId); continue; }
      if (r === "no-pixels") {
        res.pending.push(op.clipId);
        res.note = "matte evaluation needs pixel access — unavailable";
        continue;
      }
    }
    if (inspect?.mode === "alpha") {
      if (!lay.getImageData || !lay.putImageData) {
        res.pending.push(op.clipId);
        res.note = "alpha inspection needs pixel access — unavailable";
        continue;
      }
      const img = lay.getImageData(0, 0, canvas.w, canvas.h);
      alphaToLuma(img);
      lay.putImageData(img, 0, 0);
    }
    ctx.save();
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = inspect
      ? "source-over" : BLEND_TO_GCO[op.blendMode ?? "normal"];
    ctx.drawImage(lay.canvas as unknown as CanvasImageSource,
      0, 0, canvas.w, canvas.h, 0, 0, canvas.w, canvas.h);
    ctx.restore();
    res.drawn.push(op.clipId);
  }
  ctx.restore();
  return res;
}
