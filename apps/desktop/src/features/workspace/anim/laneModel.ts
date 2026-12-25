/** AVEP-1-I5 — pure lane model for the graphical animation lanes.
 *
 * Display space is clip-local frames (what the ruler shows); stored
 * frames live in each channel's own domain. Drag deltas are applied in
 * display space so multi-key moves preserve relative offsets visually;
 * each key's stored frame is then resolved through the authoritative
 * domain mapping (channelEvalFrame / origin). Component-free so the
 * geometry, snapping and op construction stay unit-testable. */

import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import {
  channelEvalFrame, keyDisplayFrame, opAnimMove, opAnimSet,
  type AnimOp,
} from "./animBridge";
import { PARAMS } from "./animEval";

export interface LaneKeyView {
  channelId: string;
  keyId: string;
  param: string;
  /** Displayed clip-local position — null when the domain mapping
   * produces no clip-local coordinate (reserved domains). */
  disp: number | null;
  /** Coordinate in the channel's own editing domain (clip-local or
   * absolute source frame) — what the inspector edits numerically. */
  coord: number | null;
  /** Stored channel frame (verbatim). */
  stored: number;
  value: number;
  interp: string;
  /** 0 <= disp < extent — inside the clip's visible span. */
  inClip: boolean;
}

export interface LaneView {
  param: string;
  channel: AnimChannelRow | null;
  editable: boolean;
  enabled: boolean;
  animated: boolean;
  keys: LaneKeyView[];
}

const EDITABLE = new Set(["clip_local", "source_content"]);

/** Coordinate in the channel's own domain (mirrors AnimationPage's
 * keyCoord): clip-local keys display at stored + origin; source keys
 * display at their absolute source frame. */
export function channelCoord(
  ch: AnimChannelRow, storedFrame: number,
): number | null {
  if (ch.time_domain === "clip_local") {
    return storedFrame + ch.origin_tl_frames;
  }
  if (ch.time_domain === "source_content") return storedFrame;
  return null;
}

export function laneViews(
  clip: TimelineClip,
  tl: Pick<TimelineDetail, "fps_num" | "fps_den">,
  extent: number,
): LaneView[] {
  const channels = clip.animation?.channels ?? [];
  const byParam = new Map(channels.map((c) => [c.param, c]));
  return Object.keys(PARAMS).map((param) => {
    const ch = byParam.get(param) ?? null;
    const editable = !ch || EDITABLE.has(ch.time_domain);
    const keys: LaneKeyView[] = (ch?.keys ?? []).map((k) => {
      const disp = ch ? keyDisplayFrame(ch, k.frame, clip, tl) : null;
      return {
        channelId: ch!.id,
        keyId: k.id,
        param,
        disp,
        coord: ch ? channelCoord(ch, k.frame) : null,
        stored: k.frame,
        value: k.value,
        interp: k.interp,
        inClip: disp !== null && disp >= 0 && disp < extent,
      };
    });
    return {
      param,
      channel: ch,
      editable,
      enabled: ch?.enabled ?? false,
      animated: !!ch && ch.enabled && ch.keys.length > 0,
      keys,
    };
  });
}

/** Marker glyph + text label per interpolation mode — non-color-only
 * status signaling. */
export const INTERP_GLYPH: Record<string, { glyph: string; label: string }> = {
  hold: { glyph: "■", label: "hold" },
  linear: { glyph: "◆", label: "linear" },
  ease_in_out: { glyph: "◈", label: "ease in/out" },
  bezier: { glyph: "∿", label: "bezier" },
};
export const interpGlyph = (interp: string) =>
  INTERP_GLYPH[interp] ?? { glyph: "◇", label: interp };

/** Deterministic frame snap: snap to a candidate target frame within
 * `snapF` frames (nearest wins), else round to the integer grid.
 * Never returns < 0. */
export function snapFrame(
  raw: number, targets: readonly number[], snapF: number,
): { frame: number; snappedTo: "key" | "edge" | "frame" } {
  let best = Infinity;
  let bestF = -1;
  for (const t of targets) {
    const d = Math.abs(raw - t);
    if (d <= snapF && d < best) { best = d; bestF = t; }
  }
  if (bestF >= 0) return { frame: Math.max(0, bestF), snappedTo: "key" };
  return { frame: Math.max(0, Math.round(raw)), snappedTo: "frame" };
}

/** Where a dragged key would land — per-key result so a multi-key
 * move can report unmappable members instead of dropping them
 * silently. `newDisp` is the proposed clip-local position; `stored`
 * the channel-domain frame the op must carry; `storedFrame` the raw
 * stored row frame (for collision checks). */
export interface MovedKey {
  channelId: string;
  keyId: string;
  param: string;
  stored: number;         // resolved stored frame
  coord: number;          // coordinate in the channel's edit domain
  disp: number;           // clip-local display position
}

export interface MovePlan {
  moved: MovedKey[];
  issues: string[];
}

/** Resolve a display-space drag delta into concrete stored targets.
 * `delta` is an integer display-frame delta already snapped by the
 * caller. Keys whose new position does not map integrally into their
 * channel's domain, or whose stored frame would go negative, are
 * reported — never silently clamped or dropped. */
export function movePlan(
  clip: TimelineClip,
  tl: Pick<TimelineDetail, "fps_num" | "fps_den">,
  keys: LaneKeyView[],
  channels: AnimChannelRow[],
  delta: number,
): MovePlan {
  const moved: MovedKey[] = [];
  const issues: string[] = [];
  const byId = new Map(channels.map((c) => [c.id, c]));
  for (const k of keys) {
    const ch = byId.get(k.channelId);
    if (!ch) {
      issues.push(`key ${k.keyId}: channel ${k.channelId} no longer exists`);
      continue;
    }
    if (!EDITABLE.has(ch.time_domain)) {
      issues.push(`key ${k.keyId}: ${ch.time_domain} is a reserved ` +
        "time domain — its keys are read-only");
      continue;
    }
    if (k.disp === null || k.coord === null) {
      issues.push(`key ${k.keyId}: no clip-local coordinate — ` +
        "edit it numerically instead");
      continue;
    }
    const newDisp = k.disp + delta;
    if (newDisp < 0) {
      issues.push(`key ${k.keyId}: would land before clip frame 0`);
      continue;
    }
    // Stored target: for clip_local the display delta is 1:1 (origin
    // cancels); for source_content map the new clip-local position
    // through the rational domain mapping — integral results only.
    const stored = channelEvalFrame(ch, newDisp, clip, tl);
    if (stored === null) {
      issues.push(`key ${k.keyId}: clip-local ${newDisp} maps to a ` +
        "fractional source frame — drop it on a render boundary");
      continue;
    }
    const coord = channelCoord(ch, stored);
    if (coord === null) {
      issues.push(`key ${k.keyId}: resolved frame ${stored} has no ` +
        "editable coordinate");
      continue;
    }
    moved.push({ channelId: ch.id, keyId: k.keyId, param: k.param,
      stored, coord, disp: newDisp });
  }
  return { moved, issues };
}

/** Would moving `keyId` to stored frame `stored` collide with another
 * key on the same channel? Default collision rejection is preserved —
 * the caller decides whether to require replace=true. */
export function collisionAt(
  ch: AnimChannelRow, keyId: string, stored: number,
): string | null {
  const other = ch.keys.find((k) => k.id !== keyId && k.frame === stored);
  return other ? other.id : null;
}

/** Build the anim.move ops for a resolved MovePlan. `replace` is only
 * set when the caller explicitly authorized displacement; collisions
 * are otherwise left for the preview to refuse. frame_domain "channel"
 * carries the resolved stored frame verbatim — the mapping was already
 * resolved by movePlan, so no domain ambiguity reaches the planner. */
export function moveOps(
  clipId: string, moved: MovedKey[], opts?: { replace?: boolean },
): AnimOp[] {
  return moved.map((m) => opAnimMove(clipId, {
    channelId: m.channelId,
    keyId: m.keyId,
    frame: m.stored,
    frameDomain: "channel",
    ...(opts?.replace ? { replace: true } : {}),
  }));
}

/** Build an anim.set op for a new key at a clip-local display frame on
 * a param — param-scoped so a missing channel is created clip_local;
 * when the existing channel is source_content the explicit
 * frame_domain converts (and the caller pre-checked integrality via
 * channelEvalFrame so no silent quantization reaches the planner). */
export function addKeyOp(
  clipId: string, param: string, dispFrame: number,
  value: number, interp: string,
): AnimOp {
  return opAnimSet(clipId, {
    param, frame: dispFrame, frameDomain: "clip_local",
    value, interp });
}
