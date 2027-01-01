/** AVEP-4-I4 — source-domain observation canvas.
 *
 * The canvas paints the DECODED source frame of the focused clip's
 * pinned source (rVFC-verified where supported — the honesty state is
 * labelled, never implied). Observation geometry lives in source
 * space, so overlays draw straight onto the image with the same
 * fit→zoom→pan affine the user manipulates. Edits stage a governed
 * trk.correct/trk.correct.move proposal — the canvas itself never
 * commits and never fabricates an observation.
 *
 * Frame-status contract (P1-I12 convention):
 *   verified   → image + overlays, "verified" label
 *   unverified → image + overlays, "unverified source mapping" label
 *   pending    → "decoding frame…" (no stale image presented as live)
 *   failure    → coordinate canvas mode: source-space grid only, the
 *                failure reason labelled; overlays still draw (the
 *                coordinate space is honest even when pixels aren't)
 */
import { useCallback, useEffect, useMemo, useRef, useState }
  from "react";
import type {
  TimelineClip, TimelineDetail, TrackingObservation,
  TrackingTrackRow,
} from "../../../api/types";
import {
  VideoFrameSource, type Drawable,
} from "../preview/frameSource";
import { sourceMapping } from "../preview/frameMap";
import {
  FIT_VIEW, KIND_COLOR, KIND_LABEL, hitTestObs, srcToView,
  viewToSrc, zoomAt, type SrcView,
} from "./trackingMath";

/** One resolved overlay: the track row + its authoritative evaluated
 * observation at the displayed source frame (fetched by the parent —
 * the canvas never re-derives a stored row). */
export interface CanvasOverlay {
  track: TrackingTrackRow;
  obs: TrackingObservation;
}

/** A geometry staged by a canvas gesture, awaiting governed
 * preview → approval (drawn dashed, never presented as committed). */
export interface StagedGeom {
  trackId: string;
  frame: number;
  point?: [number, number];
  rect?: [number, number, number, number];
  /** Moving an existing correction — commits as trk.correct.move. */
  correctionId?: string | null;
}

type FrameStatus =
  | { status: "pending" }
  | { status: "verified" | "unverified"; drawable: Drawable }
  | { status: "failed"; reason: string };

interface Drag {
  mode: "pan" | "point" | "rect" | "rect-edge";
  trackId?: string;
  correctionId?: string | null;
  startX: number; startY: number;
  /** rect editing: which corner handle (0..3 = TL,TR,BR,BL). */
  corner?: number;
  orig?: { point?: [number, number];
           rect?: [number, number, number, number] };
  cur?: { point?: [number, number];
          rect?: [number, number, number, number] };
  moved: boolean;
}

export function ObsCanvas({
  projectId, clip, detail, tlFrame, srcDims,
  overlays, selectedTrackId, onSelectTrack,
  onStageCorrection, stagedGeom, overlayOn,
  busy,
}: {
  projectId: string;
  clip: TimelineClip;
  detail: TimelineDetail;
  /** Absolute timeline playhead (source frame derives from it). */
  tlFrame: number;
  srcDims: { w: number; h: number; frames: number } | null;
  overlays: CanvasOverlay[];
  selectedTrackId: string | null;
  onSelectTrack: (id: string | null) => void;
  onStageCorrection: (g: StagedGeom) => void;
  stagedGeom: StagedGeom | null;
  overlayOn: (trackId: string) => boolean;
  busy: boolean;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ w: 640, h: 360 });
  const [view, setView] = useState<SrcView>(FIT_VIEW);
  const [frame, setFrame] = useState<FrameStatus>({ status: "pending" });
  const [srcFrame, setSrcFrame] = useState<number | null>(null);
  const drag = useRef<Drag | null>(null);
  const gen = useRef(0);
  const src = useRef<VideoFrameSource | null>(null);
  const lastSeek = useRef<number>(-1);

  const sm = useMemo(
    () => sourceMapping(clip, detail, tlFrame), [clip, detail, tlFrame]);

  /* Prepare + dispose the decoded source (pinned asset identity). */
  useEffect(() => {
    const v = new VideoFrameSource(projectId, clip.source_asset_id,
      clip.src_fps_num, clip.src_fps_den);
    src.current = v;
    let dead = false;
    v.prepare().catch(() => {
      if (!dead) setFrame({
        status: "failed",
        reason: "source frame decode failed — coordinate canvas only" });
    });
    return () => { dead = true; v.dispose?.(); src.current = null; };
  }, [projectId, clip.source_asset_id,
      clip.src_fps_num, clip.src_fps_den]);

  /* Decode the presented source frame on playhead moves. */
  useEffect(() => {
    if (!sm) { setSrcFrame(null); return; }
    const idx = sm.frameIdx;
    setSrcFrame(idx);
    const v = src.current;
    if (!v) return;
    const g = ++gen.current;
    setFrame((f) => f.status === "pending" ? f : { status: "pending" });
    lastSeek.current = idx;
    v.frameAt(idx, sm.winLo, sm.winHi, g,
              (g2) => gen.current === g2).then((r) => {
      if (gen.current !== g) return;
      if (!r.ok || !r.drawable) {
        setFrame({ status: "failed",
          reason: r.reason === "superseded"
            ? "frame decode superseded"
            : `${r.reason ?? "decode failed"} — coordinate canvas only` });
        return;
      }
      setFrame({ status: r.verified ? "verified" : "unverified",
                 drawable: r.drawable });
    }).catch(() => {
      if (gen.current === g) setFrame({
        status: "failed",
        reason: "frame decode error — coordinate canvas only" });
    });
  }, [sm]);

  /* Track canvas element size. */
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect();
      setSize({ w: Math.max(64, r.width), h: Math.max(64, r.height) });
    });
    ro.observe(el);
    const r = el.getBoundingClientRect();
    setSize({ w: Math.max(64, r.width), h: Math.max(64, r.height) });
    return () => ro.disconnect();
  }, []);

  const srcW = srcDims?.w ?? 0;
  const srcH = srcDims?.h ?? 0;

  /* ── draw ── */
  useEffect(() => {
    const el = canvasRef.current;
    if (!el) return;
    const dpr = Math.max(1, window.devicePixelRatio || 1);
    el.width = Math.round(size.w * dpr);
    el.height = Math.round(size.h * dpr);
    const ctx = el.getContext("2d");
    if (!ctx) return;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, size.w, size.h);
    ctx.fillStyle = "#0c111c";
    ctx.fillRect(0, 0, size.w, size.h);

    const toV = (x: number, y: number) =>
      srcToView(x, y, srcW, srcH, size.w, size.h, view);
    const [ox0, oy0] = toV(0, 0);
    const [ox1, oy1] = toV(srcW, srcH);

    if ((frame.status === "verified" || frame.status === "unverified")
        && frame.drawable.draw) {
      ctx.drawImage(frame.drawable.draw, ox0, oy0,
                    ox1 - ox0, oy1 - oy0);
    } else {
      /* coordinate canvas: honest source-space grid. */
      ctx.strokeStyle = "#283850";
      ctx.fillStyle = "#101828";
      ctx.fillRect(ox0, oy0, ox1 - ox0, oy1 - oy0);
      for (let gx = 0; gx <= srcW; gx += Math.max(8, srcW / 8)) {
        const [x] = toV(gx, 0);
        ctx.beginPath(); ctx.moveTo(x, oy0); ctx.lineTo(x, oy1);
        ctx.stroke();
      }
      for (let gy = 0; gy <= srcH; gy += Math.max(8, srcH / 8)) {
        const [, y] = toV(0, gy);
        ctx.beginPath(); ctx.moveTo(ox0, y); ctx.lineTo(ox1, y);
        ctx.stroke();
      }
      if (srcW > 0) {
        ctx.fillStyle = "#7e899b";
        ctx.font = "10px sans-serif";
        ctx.fillText(`0,0`, ox0 + 3, oy0 + 11);
        ctx.fillText(`${srcW},${srcH}`,
          ox1 - 42, oy1 - 5);
      }
    }

    /* overlays — skipped while a drag ghosts the same geometry. */
    const ghosted = drag.current;
    for (const ov of overlays) {
      if (!overlayOn(ov.track.id)) continue;
      const skip = ghosted && ghosted.trackId === ov.track.id
        && ghosted.mode !== "pan" && ghosted.moved;
      const obs = skip
        ? { ...ov.obs,
            point: ghosted!.cur?.point ?? ov.obs.point,
            rect: ghosted!.cur?.rect ?? ov.obs.rect }
        : ov.obs;
      const sel = ov.track.id === selectedTrackId;
      const col = KIND_COLOR[obs.kind];
      ctx.lineWidth = sel ? 2.5 : 1.5;
      ctx.strokeStyle = col;
      ctx.fillStyle = col;
      if (obs.point) {
        const [px, py] = toV(obs.point[0], obs.point[1]);
        const r = sel ? 7 : 5;
        ctx.beginPath();
        ctx.moveTo(px - r, py); ctx.lineTo(px + r, py);
        ctx.moveTo(px, py - r); ctx.lineTo(px, py + r);
        ctx.stroke();
        ctx.beginPath(); ctx.arc(px, py, 2.5, 0, Math.PI * 2);
        ctx.fill();
      }
      if (obs.rect) {
        const [x0, y0] = toV(obs.rect[0], obs.rect[1]);
        const [x1, y1] = toV(obs.rect[0] + obs.rect[2],
                             obs.rect[1] + obs.rect[3]);
        ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
        if (sel) {
          /* corner handles for rect tracks. */
          for (const [hx, hy] of [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]) {
            ctx.fillRect(hx - 3, hy - 3, 6, 6);
          }
        }
      }
      /* label: name + kind + confidence — never colour alone. */
      const anchor = obs.point
        ? toV(obs.point[0], obs.point[1])
        : obs.rect
          ? toV(obs.rect[0], obs.rect[1] - 2)
          : null;
      if (anchor) {
        const conf = obs.confidence !== null
          && obs.confidence !== undefined
          ? ` ${obs.confidence.toFixed(2)}` : "";
        ctx.font = "10px sans-serif";
        ctx.fillStyle = "#0c111c";
        const label = `${ov.track.name} · ${KIND_LABEL[obs.kind]}${conf}`;
        ctx.fillText(label, anchor[0] + 9, anchor[1] - 7);
        ctx.fillStyle = sel ? "#edf3ff" : col;
        ctx.fillText(label, anchor[0] + 8, anchor[1] - 8);
      }
    }

    /* staged proposal geometry — dashed violet, explicitly labelled. */
    if (stagedGeom) {
      ctx.save();
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = "#8b7cf6";
      ctx.lineWidth = 2;
      ctx.fillStyle = "#8b7cf6";
      if (stagedGeom.point) {
        const [px, py] = toV(stagedGeom.point[0], stagedGeom.point[1]);
        ctx.beginPath(); ctx.arc(px, py, 8, 0, Math.PI * 2); ctx.stroke();
        ctx.fillText("proposed", px + 10, py);
      }
      if (stagedGeom.rect) {
        const [x0, y0] = toV(stagedGeom.rect[0], stagedGeom.rect[1]);
        const [x1, y1] = toV(stagedGeom.rect[0] + stagedGeom.rect[2],
                             stagedGeom.rect[1] + stagedGeom.rect[3]);
        ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
        ctx.fillText("proposed", x0 + 4, y0 - 4);
      }
      ctx.restore();
    }

    /* frame-status badge — never implied. */
    ctx.font = "11px sans-serif";
    const badge = frame.status === "pending"
      ? `decoding source frame ${srcFrame ?? "…"}`
      : frame.status === "failed"
        ? `coordinate canvas · ${frame.reason}`
        : `source frame ${srcFrame} · ${frame.status === "verified"
            ? "verified" : "UNVERIFIED mapping"}`;
    const w = ctx.measureText(badge).width + 12;
    ctx.fillStyle = frame.status === "verified" ? "#16202f" : "#3d2430";
    ctx.fillRect(6, 6, w, 18);
    ctx.strokeStyle = frame.status === "verified"
      ? "#283850" : "#e26d6d";
    ctx.strokeRect(6, 6, w, 18);
    ctx.fillStyle = frame.status === "verified" ? "#aebbd0" : "#e26d6d";
    ctx.fillText(badge, 12, 19);
  }, [size, view, frame, overlays, selectedTrackId, stagedGeom,
      srcW, srcH, overlayOn, srcFrame]);

  /* ── interaction ── */
  const toSrc = useCallback((vx: number, vy: number) =>
    viewToSrc(vx, vy, srcW, srcH, size.w, size.h, view),
    [srcW, srcH, size, view]);

  const pick = (vx: number, vy: number):
    { trackId: string; obs: TrackingObservation;
      part: string; corner?: number } | null => {
    /* precise targets win over region bodies: selected-rect corner
     * handles and point markers first (a marker inside a rect stays
     * grabbable), rect bodies second; later overlays stack above
     * earlier ones within each pass. */
    const tol = 8;
    const ordered = [...overlays].reverse();
    for (const ov of ordered) {
      if (!overlayOn(ov.track.id)) continue;
      if (ov.track.id === selectedTrackId && ov.obs.rect) {
        const corners: [number, number][] = [
          [ov.obs.rect[0], ov.obs.rect[1]],
          [ov.obs.rect[0] + ov.obs.rect[2], ov.obs.rect[1]],
          [ov.obs.rect[0] + ov.obs.rect[2], ov.obs.rect[1] + ov.obs.rect[3]],
          [ov.obs.rect[0], ov.obs.rect[1] + ov.obs.rect[3]],
        ];
        for (let i = 0; i < 4; i++) {
          const [hx, hy] = srcToView(corners[i][0], corners[i][1],
            srcW, srcH, size.w, size.h, view);
          if (Math.hypot(vx - hx, vy - hy) <= tol) {
            return { trackId: ov.track.id, obs: ov.obs,
                     part: "rect-edge", corner: i };
          }
        }
      }
      if (ov.obs.point) {
        const part = hitTestObs(ov.obs, vx, vy,
          srcW, srcH, size.w, size.h, view, tol);
        if (part) return { trackId: ov.track.id, obs: ov.obs, part };
      }
    }
    for (const ov of ordered) {
      if (!overlayOn(ov.track.id) || !ov.obs.rect) continue;
      const part = hitTestObs(ov.obs, vx, vy,
        srcW, srcH, size.w, size.h, view, tol);
      if (part) return { trackId: ov.track.id, obs: ov.obs, part };
    }
    return null;
  };

  /* event positions arrive in display px; the drawing/hit-test space
     is the floored `size` — scale display→view before use (identity
     when the canvas renders at its backing size). */
  const toViewPt = (e: { clientX: number; clientY: number })
      : [number, number] => {
    const r = canvasRef.current!.getBoundingClientRect();
    const kx = r.width > 0 ? size.w / r.width : 1;
    const ky = r.height > 0 ? size.h / r.height : 1;
    return [(e.clientX - r.left) * kx, (e.clientY - r.top) * ky];
  };

  const onDown = (e: React.PointerEvent) => {
    if (busy) return;
    const [vx, vy] = toViewPt(e);
    const hit = srcFrame !== null ? pick(vx, vy) : null;
    if (hit) {
      onSelectTrack(hit.trackId);
      const ov = hit.obs;
      drag.current = {
        mode: hit.part === "point" ? "point"
          : hit.part === "rect-edge" ? "rect-edge" : "rect",
        trackId: hit.trackId,
        correctionId: ov.kind === "corrected" ? ov.correction_id : null,
        corner: hit.corner,
        startX: vx, startY: vy,
        orig: { point: ov.point ? [...ov.point] as [number, number] : undefined,
                rect: ov.rect ? [...ov.rect] as [number, number, number, number] : undefined },
        moved: false };
    } else {
      drag.current = { mode: "pan", startX: vx, startY: vy,
                       moved: false };
    }
    canvasRef.current?.setPointerCapture(e.pointerId);
  };

  const onMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const [vx, vy] = toViewPt(e);
    if (d.mode === "pan") {
      const dx = vx - d.startX, dy = vy - d.startY;
      if (Math.abs(dx) + Math.abs(dy) > 2) d.moved = true;
      if (d.moved) {
        setView((v) => ({ ...v,
          panX: v.panX + dx, panY: v.panY + dy }));
        d.startX = vx; d.startY = vy;
      }
      return;
    }
    const [sx, sy] = toSrc(vx, vy);
    const cx = Math.min(srcW, Math.max(0, sx));
    const cy = Math.min(srcH, Math.max(0, sy));
    d.moved = true;
    if (d.mode === "point") {
      d.cur = { point: [Math.round(cx), Math.round(cy)] };
    } else if (d.mode === "rect" && d.orig?.rect) {
      const [ox, oy] = toSrc(d.startX, d.startY);
      d.cur = { rect: [
        Math.round(d.orig.rect[0] + (cx - ox)),
        Math.round(d.orig.rect[1] + (cy - oy)),
        d.orig.rect[2], d.orig.rect[3]] };
    } else if (d.mode === "rect-edge" && d.orig?.rect
               && d.corner !== undefined) {
      const [x0, y0, w0, h0] = d.orig.rect;
      const x1 = x0 + w0, y1 = y0 + h0;
      const [ax, ay] = [[x1, y1], [x0, y1], [x0, y0], [x1, y0]]
        [d.corner];
      const rx = Math.min(ax, cx), ry = Math.min(ay, cy);
      d.cur = { rect: [Math.round(rx), Math.round(ry),
        Math.max(1, Math.round(Math.abs(cx - ax))),
        Math.max(1, Math.round(Math.abs(cy - ay)))] };
    }
    /* force a redraw of the ghost frame */
    setView((v) => ({ ...v }));
  };

  const onUp = () => {
    const d = drag.current;
    drag.current = null;
    if (!d || !d.moved || d.mode === "pan" || !d.trackId
        || srcFrame === null) {
      setView((v) => ({ ...v }));
      return;
    }
    onStageCorrection({
      trackId: d.trackId, frame: srcFrame,
      point: d.cur?.point, rect: d.cur?.rect,
      correctionId: d.correctionId ?? null });
    setView((v) => ({ ...v }));
  };

  const onWheel = (e: React.WheelEvent) => {
    const [vx, vy] = toViewPt(e);
    setView((v) => zoomAt(v, vx, vy,
      size.w, size.h, e.deltaY < 0 ? 1.15 : 1 / 1.15));
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && drag.current) {
        drag.current = null; setView((v) => ({ ...v }));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div ref={boxRef} data-testid="obs-canvas"
         className="relative h-full w-full overflow-hidden rounded
                    border border-line bg-ink">
      <canvas ref={canvasRef}
              className="h-full w-full cursor-crosshair touch-none"
              onPointerDown={onDown}
              onPointerMove={onMove}
              onPointerUp={onUp}
              onWheel={onWheel}
              aria-label="source-frame observation canvas"/>
      <div className="absolute bottom-1.5 right-1.5 flex gap-1">
        <button type="button"
                className="rounded border border-line bg-panel px-1.5
                           py-0.5 text-[10px] text-muted
                           hover:text-fg"
                onClick={() => setView((v) =>
                  ({ ...v, zoom: Math.max(0.25, v.zoom / 1.3) }))}
                aria-label="zoom out">−</button>
        <button type="button"
                className="rounded border border-line bg-panel px-1.5
                           py-0.5 text-[10px] text-muted
                           hover:text-fg"
                onClick={() => setView(FIT_VIEW)}
                aria-label="fit view">fit</button>
        <button type="button"
                className="rounded border border-line bg-panel px-1.5
                           py-0.5 text-[10px] text-muted
                           hover:text-fg"
                onClick={() => setView((v) =>
                  ({ ...v, zoom: Math.min(32, v.zoom * 1.3) }))}
                aria-label="zoom in">+</button>
      </div>
    </div>
  );
}
