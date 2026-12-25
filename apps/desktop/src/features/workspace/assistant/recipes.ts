/** AVEP-1-I5 — bounded animation recipe library (deterministic, local,
 * rule-based). Each recipe plans staged anim.set ops against the
 * authoritative clip context — recommended starting values that adapt
 * to the real clip duration, frame rate, channel state and existing
 * animation. Nothing here executes; ops are previewed → approved →
 * committed through the nine-command bridge. */

import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import {
  channelEvalFrame, evaluatedParams, opAnimSet, type AnimOp,
} from "../anim/animBridge";
import { PARAMS, type InterpMode } from "../anim/animEval";

export const RECIPE_IDS = [
  "fade_in", "fade_out", "zoom_in", "zoom_out", "slide_in",
  "rotate_subtle",
] as const;
export type RecipeId = (typeof RECIPE_IDS)[number];

export interface RecipeSpec {
  id: RecipeId;
  label: string;
  /** novice-facing one-liner — what it does, no jargon. */
  summary: string;
  params: string[];
  defaultInterp: InterpMode;
  /** default span: "whole" = clip start→end; "head"/"tail" ≈ 1 s. */
  defaultSpan: "whole" | "head" | "tail";
}

export const RECIPES: readonly RecipeSpec[] = [
  { id: "fade_in", label: "Fade in",
    summary: "Opacity rises from 0% to its current look over ~1 second",
    params: ["opacity"], defaultInterp: "ease_in_out",
    defaultSpan: "head" },
  { id: "fade_out", label: "Fade out",
    summary: "Opacity eases down to 0% across the final ~1 second",
    params: ["opacity"], defaultInterp: "ease_in_out",
    defaultSpan: "tail" },
  { id: "zoom_in", label: "Gentle zoom in",
    summary: "Both scale axes grow ~10% across the clip",
    params: ["scale_x", "scale_y"], defaultInterp: "ease_in_out",
    defaultSpan: "whole" },
  { id: "zoom_out", label: "Gentle zoom out",
    summary: "Both scale axes shrink ~10% across the clip",
    params: ["scale_x", "scale_y"], defaultInterp: "ease_in_out",
    defaultSpan: "whole" },
  { id: "slide_in", label: "Slide in",
    summary: "Position glides from an offset onto its current spot",
    params: ["pos_x", "pos_y"], defaultInterp: "ease_in_out",
    defaultSpan: "whole" },
  { id: "rotate_subtle", label: "Subtle rotation",
    summary: "Rotates ~5° across the clip",
    params: ["rotation_deg"], defaultInterp: "ease_in_out",
    defaultSpan: "whole" },
];

/** Default slide offset in fitted-rect pixels — an honest constant:
 * we do NOT claim the clip starts off-screen (no fitted-geometry
 * authority here); we describe the actual positional offset. */
export const DEFAULT_SLIDE_OFFSET_PX = 160;
export const DEFAULT_ZOOM_FACTOR = 1.10;
export const DEFAULT_ROTATE_DEG = 5;

export interface Overrides {
  /** absolute span in frames (from "N seconds"/"N frames"). */
  durationFrames?: number;
  /** recipe-specific magnitude: zoom %, slide px, rotation °, or
   * fade target opacity fraction (0–1). */
  magnitude?: number;
  direction?: "left" | "right" | "up" | "down";
  interp?: InterpMode;
  placement?: "start" | "end" | "whole";
  /** explicit displacement authorization ("replace existing keys"). */
  replace?: boolean;
}

export interface RecipeCtx {
  clip: TimelineClip;
  detail: Pick<TimelineDetail, "fps_num" | "fps_den">;
  /** clip-local extent in frames (float). */
  extent: number;
}

export interface PlannedKey { param: string; frame: number; value: number }

export interface RecipePlan {
  ok: boolean;
  recipe: RecipeId;
  /** staged ops when ok — always param-scoped anim.set. */
  ops: AnimOp[];
  /** human explanations: what/why/where/how long/interp/conflicts. */
  explain: string[];
  /** existing-animation disclosures (non-blocking). */
  conflicts: string[];
  /** blocking problems — clarification or different input required. */
  issues: string[];
  /** whether any op carries replace:true (displacement authorized). */
  usesReplace: boolean;
}

const fail = (recipe: RecipeId, issues: string[],
              explain: string[] = [], conflicts: string[] = []): RecipePlan =>
  ({ ok: false, recipe, ops: [], explain, conflicts, issues,
     usesReplace: false });

/** Last integral clip-local frame inside the extent. */
export const lastClipFrame = (extent: number) =>
  Math.max(0, Math.ceil(extent - 1e-6) - 1);

const spanOf = (
  spec: RecipeSpec, ov: Overrides, lastIn: number, fps: number,
): [number, number] => {
  // Head/tail recipes default to ≈1 second — never silently the whole
  // clip; an explicit duration override wins and is clamped honestly.
  const dur = ov.durationFrames ?? Math.max(1, Math.round(fps));
  const place = ov.placement
    ?? (spec.defaultSpan === "whole" ? "whole"
      : spec.defaultSpan === "head" ? "start" : "end");
  if (place === "whole") return [0, lastIn];
  const d = Math.min(dur, lastIn);
  if (place === "start") return [0, d];
  return [lastIn - d, lastIn];
};

/** Evaluated value of `param` at clip-local frame f — the same
 * conformant evaluator the workspace uses. */
export function evalAt(
  ctx: RecipeCtx, param: string, f: number,
): number | null {
  const anim = ctx.clip.animation;
  const out = evaluatedParams(anim, ctx.clip, f, ctx.detail);
  return out.values[param] ?? null;
}

/** Find a collision-free frame near `want` for channel `ch` (null =
 * a new clip_local channel — always fine). Honors source_content
 * integrality (no silent rounding) and existing stored keys. When
 * `replace` is authorized a colliding frame is accepted and the
 * displaced key reported. */
function placeFrame(
  ch: AnimChannelRow | null, ctx: RecipeCtx, want: number,
  taken: Set<string>, issues: string[], replace: boolean | undefined,
  param: string,
): { frame: number; note?: string; displaced?: string } | null {
  for (const off of [0, 1, -1, 2, -2, 3, -3]) {
    const f = want + off;
    if (f < 0) continue;
    const token = `${param}@${f}`;
    if (taken.has(token)) continue;
    let displaced: string | undefined;
    if (ch) {
      if (ch.time_domain === "source_content") {
        if (channelEvalFrame(ch, f, ctx.clip, ctx.detail) === null) {
          continue; // non-integral — never silently quantize
        }
        const sf = channelEvalFrame(ch, f, ctx.clip, ctx.detail)!;
        const other = ch.keys.find((k) => k.frame === sf);
        if (other && !replace) continue;
        if (other) displaced = other.id;
      } else if (ch.time_domain === "clip_local") {
        const stored = f - ch.origin_tl_frames;
        if (stored < 0) continue;
        const other = ch.keys.find((k) => k.frame === stored);
        if (other && !replace) continue;
        if (other) displaced = other.id;
      } else {
        issues.push(`${ch.param}: ${ch.time_domain} is a reserved ` +
          "time domain — recipe keys cannot target it");
        return null;
      }
    }
    taken.add(token);
    return { frame: f, displaced, ...(off !== 0
      ? { note: `frame ${want} already held a key — placed at ${f}` }
      : {}) };
  }
  return null;
}

/** Emit a param-scoped anim.set for a planned key; frame_domain
 * "clip_local" makes the displayed-frame intent explicit (the backend
 * converts for source_content channels; we pre-checked integrality). */
const keyOp = (clipId: string, k: PlannedKey, interp: InterpMode,
               replace?: boolean): AnimOp =>
  opAnimSet(clipId, {
    param: k.param, frame: k.frame, frameDomain: "clip_local",
    value: k.value, interp, ...(replace ? { replace: true } : {}) });

/** Describe existing animation on the target params — non-blocking
 * disclosure; the preview remains the authority on displacement. */
function channelConflicts(
  ctx: RecipeCtx, params: string[], replace: boolean | undefined,
): { conflicts: string[]; blockers: string[] } {
  const conflicts: string[] = [];
  const blockers: string[] = [];
  const channels = ctx.clip.animation?.channels ?? [];
  for (const p of params) {
    const ch = channels.find((c) => c.param === p);
    if (!ch) continue;
    if (ch.time_domain === "source_content") {
      conflicts.push(`${p}: existing keys live in source-content ` +
        "space — new keys are placed only at frames that map exactly");
    }
    if (ch.keys.length) {
      conflicts.push(`${p}: channel already holds ${ch.keys.length} ` +
        `keyframe${ch.keys.length === 1 ? "" : "s"} — new keys are ` +
        "added alongside; the preview shows the combined result" +
        (replace ? " (replace authorized for collisions)" : ""));
    }
    if (!ch.enabled) {
      conflicts.push(`${p}: channel is disabled — the proposal keeps ` +
        "it disabled; enable it in the inspector for the keys to " +
        "drive the value");
    }
  }
  return { conflicts, blockers };
}

export function planRecipe(
  recipeId: RecipeId, ctx: RecipeCtx, ov: Overrides = {},
): RecipePlan {
  const spec = RECIPES.find((r) => r.id === recipeId)!;
  const interp = ov.interp ?? spec.defaultInterp;
  const explain: string[] = [
    `${spec.label}: ${spec.summary}`,
    `Interpolation: ${interp} · clip ${ctx.clip.id} on timeline ` +
      `${ctx.clip.timeline_id}`,
  ];
  const fps = ctx.detail.fps_num / ctx.detail.fps_den;
  const lastIn = lastClipFrame(ctx.extent);
  const { conflicts, blockers } =
    channelConflicts(ctx, spec.params, ov.replace);
  if (lastIn < 1) {
    return fail(recipeId, [
      `${spec.label}: the clip is only ${Math.round(ctx.extent)} ` +
        "frame(s) long — too short for two distinct keyframe " +
        "endpoints",
    ], explain, conflicts);
  }
  const [f0, f1] = spanOf(spec, ov, lastIn, fps);
  if (f1 <= f0) {
    return fail(recipeId, [
      `${spec.label}: duration ${ov.durationFrames ?? 0}f leaves no ` +
        "room for distinct start/end keyframes",
    ], explain, conflicts);
  }
  explain.push(
    `Keyframes at clip-local frames ${f0} → ${f1}` +
    (ov.durationFrames
      ? ` (~${Math.round(((f1 - f0) / fps) * 100) / 100}s — your duration, `
        + "clamped to the clip)"
      : spec.defaultSpan === "whole"
        ? ` (the full ~${Math.round((lastIn / fps) * 100) / 100}s of the clip)`
        : ` (~${Math.round(((f1 - f0) / fps) * 100) / 100}s ≈ one second, `
          + "clamped to the clip)"));

  const keys: PlannedKey[] = [];
  const taken = new Set<string>();
  const issues: string[] = [...blockers];
  const channels = ctx.clip.animation?.channels ?? [];
  const chOf = (p: string) => channels.find((c) => c.param === p) ?? null;
  const put = (param: string, frame: number, value: number) => {
    const spot = placeFrame(chOf(param), ctx, frame, taken, issues,
      ov.replace, param);
    if (!spot) {
      issues.push(`${param}: no free frame near ${frame} — ` +
        "existing keys occupy every candidate; say 'replace existing " +
        "keys' to displace or move them first");
      return;
    }
    if (spot.note) explain.push(`${param}: ${spot.note}`);
    if (spot.displaced) {
      conflicts.push(`${param}: the key at frame ${spot.frame} ` +
        `displaces existing key ${spot.displaced} — authorized by ` +
        "your 'replace' instruction and disclosed in the preview");
    }
    keys.push({ param, frame: spot.frame, value });
  };

  switch (recipeId) {
    case "fade_in": {
      const target = ov.magnitude ?? evalAt(ctx, "opacity", f1) ?? 1;
      put("opacity", f0, 0);
      put("opacity", f1, target);
      explain.push(`Fades opacity 0% → ${Math.round(target * 100)}% ` +
        "— a gentle entrance that reads clearly to a viewer");
      break;
    }
    case "fade_out": {
      const start = ov.magnitude ?? evalAt(ctx, "opacity", f0) ?? 1;
      put("opacity", f0, start);
      put("opacity", f1, 0);
      explain.push(`Fades opacity ${Math.round(start * 100)}% → 0% ` +
        "across the end of the clip");
      break;
    }
    case "zoom_in":
    case "zoom_out": {
      const m = ov.magnitude !== undefined
        ? 1 + ov.magnitude / 100
        : DEFAULT_ZOOM_FACTOR;
      const factor = recipeId === "zoom_in" ? m : 1 / m;
      for (const p of ["scale_x", "scale_y"] as const) {
        const s0 = evalAt(ctx, p, f0) ?? PARAMS[p].default;
        put(p, f0, s0);
        put(p, f1, s0 * factor);
      }
      explain.push(`Linked scale ${recipeId === "zoom_in" ? "grows" : "shrinks"} ` +
        `~${Math.abs(Math.round((factor - 1) * 100))}% — both axes ` +
        "together so the image never stretches");
      break;
    }
    case "slide_in": {
      const dir = ov.direction ?? "left";
      const off = ov.magnitude ?? DEFAULT_SLIDE_OFFSET_PX;
      const axis = dir === "left" || dir === "right" ? "pos_x" : "pos_y";
      const sign = dir === "left" || dir === "up" ? -1 : 1;
      const target = evalAt(ctx, axis, f1) ?? PARAMS[axis].default;
      put(axis, f0, target + sign * off);
      put(axis, f1, target);
      explain.push(`Slides ${axis} ${sign * off > 0 ? "+" : ""}` +
        `${sign * off} fitted px from the ${dir} onto its current ` +
        "position — an " +
        "offset, not a guaranteed off-screen start (the workspace " +
        "has no fitted-geometry authority to promise that)");
      break;
    }
    case "rotate_subtle": {
      const mag = ov.magnitude ?? DEFAULT_ROTATE_DEG;
      const r0 = evalAt(ctx, "rotation_deg", f0) ?? 0;
      put("rotation_deg", f0, r0);
      put("rotation_deg", f1, r0 + mag);
      explain.push(`Rotates ${r0}° → ${r0 + mag}° — a subtle lean, ` +
        "not a spin");
      break;
    }
  }

  if (issues.length) {
    return fail(recipeId, issues, explain, conflicts);
  }
  // PARAMS bounds — validate before staging (the planner re-validates).
  for (const k of keys) {
    const spec_ = PARAMS[k.param];
    if (spec_.minimum !== null && k.value < spec_.minimum) {
      return fail(recipeId, [
        `${k.param}: planned value ${k.value} is below the minimum ` +
          spec_.minimum], explain, conflicts);
    }
    if (spec_.maximum !== null && k.value > spec_.maximum) {
      return fail(recipeId, [
        `${k.param}: planned value ${k.value} is above the maximum ` +
          spec_.maximum], explain, conflicts);
    }
  }
  const ops = keys.map((k) => keyOp(ctx.clip.id, k, interp, ov.replace));
  return { ok: true, recipe: recipeId, ops, explain, conflicts,
    issues: [], usesReplace: !!ov.replace };
}
