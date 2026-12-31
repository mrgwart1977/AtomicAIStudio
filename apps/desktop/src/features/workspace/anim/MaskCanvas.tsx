/** AVEP-4-I2 — mask geometry canvas.
 *
 * An independently usable geometry-editing surface for the selected
 * mask. It edits the mask's RESOLVED shape document in SOURCE
 * coordinate space — an SVG reproduction of the canonical
 * maskshape/v1 geometry, not source imagery. The workspace has no
 * verified static source-frame pipeline, so no frame is drawn behind
 * the shape: the grid is a coordinate aid, and the presentation
 * limitation is disclosed in the surface rather than implied by a
 * stale screenshot (Package I: "provide honest coordinate-space
 * editing and explicit presentation limitations").
 *
 * Edits are transient: pointer gestures update local draft geometry
 * and deliver the finished shape to the parent on release — the
 * parent stages it through the governed mask.ops preview → approval
 * → commit path. Nothing here commits.
 */

import { useMemo, useRef, useState } from "react";
import type { MaskShape } from "./maskBridge";

const PAD = 24;
const HANDLE_R = 5;

type Pt = [number, number];

function shapePath(shape: MaskShape): string {
  const k = shape.kind;
  if (k === "rect") {
    const r = shape.rect as { cx: number; cy: number; w: number;
                              h: number; rotation_deg?: number };
    return `M ${r.cx - r.w / 2} ${r.cy - r.h / 2} h ${r.w} v ${r.h}` +
           ` h ${-r.w} Z`;
  }
  if (k === "ellipse") {
    const e = shape.ellipse as { cx: number; cy: number; rx: number;
                                 ry: number };
    // circle-approx path via two arcs
    return `M ${e.cx - e.rx} ${e.cy} ` +
           `a ${e.rx} ${e.ry} 0 1 0 ${2 * e.rx} 0 ` +
           `a ${e.rx} ${e.ry} 0 1 0 ${-2 * e.rx} 0 Z`;
  }
  if (k === "polygon") {
    const vs = (shape.polygon as { vertices: { x: number;
                                               y: number }[] })
      .vertices;
    return vs.map((v, i) =>
      `${i === 0 ? "M" : "L"} ${v.x} ${v.y}`).join(" ") + " Z";
  }
  const as = (shape.bezier as { anchors: { x: number; y: number;
                                           in: Pt; out: Pt }[] })
    .anchors;
  if (!as.length) return "";
  let d = `M ${as[0].x} ${as[0].y}`;
  for (let i = 0; i < as.length; i++) {
    const a = as[i], b = as[(i + 1) % as.length];
    d += ` C ${a.out[0]} ${a.out[1]}, ${b.in[0]} ${b.in[1]},` +
         ` ${b.x} ${b.y}`;
  }
  return d + " Z";
}

export function MaskCanvas({ shape, srcW, srcH, busy, onChange }: {
  /** Resolved shape doc (maskshape/v1 shape member). */
  shape: MaskShape;
  /** Source dims — the coordinate space the canvas draws. */
  srcW: number;
  srcH: number;
  busy: boolean;
  /** Deliver the finished edited shape (drag release). */
  onChange: (shape: MaskShape) => void;
}) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  /** live draft while a handle is held — replaces `shape` locally. */
  const [draft, setDraft] = useState<MaskShape | null>(null);
  const drag = useRef<{ kind: string; id: string;
                       handle?: "in" | "out" } | null>(null);
  const shown = draft ?? shape;
  const kind = shown.kind;

  const toSrc = (e: React.PointerEvent): Pt => {
    const r = svgRef.current!.getBoundingClientRect();
    const sx = (srcW + 2 * PAD) / r.width;
    const sy = (srcH + 2 * PAD) / r.height;
    const s = Math.max(sx, sy);
    return [(e.clientX - r.left) * s - PAD,
            (e.clientY - r.top) * s - PAD];
  };

  const begin = (e: React.PointerEvent, k: string, id: string,
                 handle?: "in" | "out") => {
    if (busy) return;
    e.stopPropagation();
    try {
      (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    } catch { /* capture is best-effort — drag still works via
                 bubbling on the svg */ }
    drag.current = { kind: k, id, handle };
  };

  const move = (e: React.PointerEvent) => {
    if (!drag.current) return;
    const [x, y] = toSrc(e);
    const s: MaskShape = JSON.parse(JSON.stringify(draft ?? shape));
    const d = drag.current;
    if (d.kind === "rect-move") {
      const r = s.rect as { cx: number; cy: number };
      r.cx = x; r.cy = y;
    } else if (d.kind === "rect-size") {
      const r = s.rect as { cx: number; cy: number; w: number;
                            h: number };
      r.w = Math.max(0.5, 2 * Math.abs(x - r.cx));
      r.h = Math.max(0.5, 2 * Math.abs(y - r.cy));
    } else if (d.kind === "ell-move") {
      const el = s.ellipse as { cx: number; cy: number };
      el.cx = x; el.cy = y;
    } else if (d.kind === "ell-rx") {
      const el = s.ellipse as { cx: number; rx: number };
      el.rx = Math.max(0.5, Math.abs(x - el.cx));
    } else if (d.kind === "ell-ry") {
      const el = s.ellipse as { cy: number; ry: number };
      el.ry = Math.max(0.5, Math.abs(y - el.cy));
    } else if (d.kind === "poly") {
      const v = (s.polygon as { vertices: { id: string; x: number;
                                            y: number }[] })
        .vertices.find((v) => v.id === d.id);
      if (v) { v.x = x; v.y = y; }
    } else if (d.kind === "bez") {
      const a = (s.bezier as { anchors: { id: string; x: number;
                                          y: number; in: Pt;
                                          out: Pt }[] })
        .anchors.find((a) => a.id === d.id);
      if (a) {
        if (d.handle === "in") a.in = [x, y];
        else if (d.handle === "out") a.out = [x, y];
        else {
          const dx = x - a.x, dy = y - a.y;
          a.x = x; a.y = y;
          a.in = [a.in[0] + dx, a.in[1] + dy];
          a.out = [a.out[0] + dx, a.out[1] + dy];
        }
      }
    }
    setDraft(s);
  };

  const end = () => {
    if (drag.current && draft) onChange(draft);
    drag.current = null;
    setDraft(null);
  };

  /* handles for the shown geometry */
  const handles = useMemo(() => {
    const out: { id: string; x: number; y: number; kind: string;
                 handle?: "in" | "out"; r?: number }[] = [];
    if (kind === "rect") {
      const r = shown.rect as { cx: number; cy: number; w: number;
                                h: number };
      out.push({ id: "c", x: r.cx, y: r.cy, kind: "rect-move" });
      out.push({ id: "sz", x: r.cx + r.w / 2, y: r.cy + r.h / 2,
                 kind: "rect-size" });
    } else if (kind === "ellipse") {
      const el = shown.ellipse as { cx: number; cy: number;
                                    rx: number; ry: number };
      out.push({ id: "c", x: el.cx, y: el.cy, kind: "ell-move" });
      out.push({ id: "rx", x: el.cx + el.rx, y: el.cy,
                 kind: "ell-rx" });
      out.push({ id: "ry", x: el.cx, y: el.cy + el.ry,
                 kind: "ell-ry" });
    } else if (kind === "polygon") {
      for (const v of (shown.polygon as { vertices: { id: string;
                                                      x: number;
                                                      y: number }[] })
          .vertices) {
        out.push({ id: v.id, x: v.x, y: v.y, kind: "poly" });
      }
    } else if (kind === "bezier") {
      for (const a of (shown.bezier as { anchors: { id: string;
                                                    x: number;
                                                    y: number;
                                                    in: Pt;
                                                    out: Pt }[] })
          .anchors) {
        out.push({ id: a.id, x: a.x, y: a.y, kind: "bez" });
        out.push({ id: a.id, x: a.in[0], y: a.in[1], kind: "bez",
                   handle: "in", r: 3.5 });
        out.push({ id: a.id, x: a.out[0], y: a.out[1], kind: "bez",
                   handle: "out", r: 3.5 });
      }
    }
    return out;
  }, [shown, kind]);

  const bezAnchorLines = useMemo(() => {
    if (kind !== "bezier") return [] as { x1: number; y1: number;
                                          x2: number; y2: number }[];
    return (shown.bezier as { anchors: { x: number; y: number;
                                         in: Pt; out: Pt }[] })
      .anchors.flatMap((a) => [
        { x1: a.x, y1: a.y, x2: a.in[0], y2: a.in[1] },
        { x1: a.x, y1: a.y, x2: a.out[0], y2: a.out[1] }]);
  }, [shown, kind]);

  const vb = `${-PAD} ${-PAD} ${srcW + 2 * PAD} ${srcH + 2 * PAD}`;
  return (
    <div data-testid="mask-canvas">
      <svg ref={svgRef}
        viewBox={vb}
        preserveAspectRatio="xMidYMid meet"
        className="h-56 w-full rounded border border-line bg-panel"
        onPointerMove={move}
        onPointerUp={end}
        onPointerLeave={end}
        role="img" aria-label="Mask geometry editor">
        {/* coordinate-space grid — a scale aid, never imagery */}
        <rect x={0} y={0} width={srcW} height={srcH}
          fill="none" stroke="currentColor"
          className="text-line" strokeWidth={1} />
        {Array.from({ length: Math.floor(srcW / 40) - 1 })
          .map((_, i) => (
            <line key={`v${i}`} x1={(i + 1) * 40} y1={0}
              x2={(i + 1) * 40} y2={srcH}
              stroke="currentColor" className="text-line/40"
              strokeWidth={0.5} />))}
        {Array.from({ length: Math.floor(srcH / 40) - 1 })
          .map((_, i) => (
            <line key={`h${i}`} x1={0} y1={(i + 1) * 40}
              x2={srcW} y2={(i + 1) * 40}
              stroke="currentColor" className="text-line/40"
              strokeWidth={0.5} />))}
        <path d={shapePath(shown)}
          fill="rgba(45, 212, 191, 0.14)" stroke="currentColor"
          className="text-teal" strokeWidth={1.5}
          data-testid="mask-canvas-shape" />
        {bezAnchorLines.map((l, i) => (
          <line key={i} x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2}
            stroke="currentColor" className="text-teal/50"
            strokeWidth={0.75} />))}
        {handles.map((h, i) => (
          <circle key={`${h.kind}-${h.id}-${h.handle ?? ""}-${i}`}
            cx={h.x} cy={h.y} r={h.r ?? HANDLE_R}
            fill={h.handle ? "rgba(45,212,191,0.4)" : "currentColor"}
            className={busy
              ? "text-faint"
              : "cursor-move text-teal hover:text-sky-300"}
            onPointerDown={(e) => begin(e, h.kind, h.id, h.handle)}
            data-testid={`mask-handle-${h.id}${h.handle
              ? `-${h.handle}` : ""}`} />
        ))}
      </svg>
      <p className="mt-1 text-faint" data-testid="mask-canvas-note">
        Source-coordinate editing ({srcW}×{srcH} source px) — the
        grid is a scale aid; no source-frame imagery is drawn.
        Rotation edits stay numeric in the inspector.
      </p>
    </div>
  );
}
