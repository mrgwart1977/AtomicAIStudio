/** AVEP-2-I3 — client helpers for the advanced keyframe operation
 * families (the governed `anim.transform` op).
 *
 * This module carries NO authority: it groups the shared canonical
 * selection into per-channel targets and assembles the versioned
 * clipboard payload. Planning, validation, collision and tangent math
 * are owned by the backend planner (`anim_transform`) — its effects
 * and refusals surface verbatim through preview → approval → commit.
 * The clipboard is in-memory only: it never persists animation and
 * never reuses source ownership or revision tokens. */

import { useSyncExternalStore } from "react";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { PARAMS } from "./animEval";
import type { KeyRef } from "./AnimLanes";
import type { AnimOp, TransformTarget } from "./animBridge";
import { opAnimTransform } from "./animBridge";

export const CLIPBOARD_VERSION = 1;

export interface ClipboardKey {
  dt: number;                 // frames after the first copied key
  value: number;
  interp: string;
  curve?: Record<string, unknown>;
}

export interface ClipboardChannel {
  param: string;
  time_domain: "clip_local" | "source_content";
  /** the fps of the domain dt is expressed in: the timeline fps for
   * clip_local channels, the clip's source fps for source_content. */
  fps_num: number;
  fps_den: number;
  keys: ClipboardKey[];
}

export interface AnimClipboardData {
  version: number;
  channels: ClipboardChannel[];
  /** disclosure only — never an authority token. */
  source_clip_id?: string;
  key_count: number;
}

/* ── in-memory clipboard store (session-scoped, never persisted) ── */

let _data: AnimClipboardData | null = null;
const _subs = new Set<() => void>();

export const animClipboard = {
  get: (): AnimClipboardData | null => _data,
  set: (d: AnimClipboardData | null) => {
    _data = d;
    _subs.forEach((f) => f());
  },
  subscribe: (f: () => void) => {
    _subs.add(f);
    return () => { _subs.delete(f); };
  },
};

export const useAnimClipboard = (): AnimClipboardData | null =>
  useSyncExternalStore(animClipboard.subscribe, animClipboard.get);

/* ── selection → planner inputs ─────────────────────────────────── */

const chanById = (clip: TimelineClip, id: string) =>
  clip.animation?.channels.find((c) => c.id === id) ?? null;

/** Group the shared selection into per-channel targets — key ids in
 * stored-frame order, one entry per channel (canonical lane order:
 * PARAMS order, not click order — stagger ordering is deterministic
 * regardless of how the user clicked). */
export function groupTargets(
  clip: TimelineClip, refs: readonly KeyRef[],
): TransformTarget[] {
  const byChan = new Map<string, string[]>();
  for (const r of refs) {
    const ch = chanById(clip, r.channelId);
    if (!ch) continue;
    const arr = byChan.get(ch.id) ?? [];
    const key = ch.keys.find((k) => k.id === r.keyId);
    if (key) arr.push(r.keyId);
    byChan.set(ch.id, arr);
  }
  const out: TransformTarget[] = [];
  const ordered = [...byChan.entries()].sort((a, b) => {
    const pa = Object.keys(PARAMS).indexOf(
      chanById(clip, a[0])?.param ?? "");
    const pb = Object.keys(PARAMS).indexOf(
      chanById(clip, b[0])?.param ?? "");
    return pa - pb;
  });
  for (const [channelId, keyIds] of ordered) {
    const ch = chanById(clip, channelId)!;
    const frameOf = new Map(ch.keys.map((k) => [k.id, k.frame]));
    out.push({
      channelId,
      keyIds: [...keyIds].sort(
        (x, y) => (frameOf.get(x) ?? 0) - (frameOf.get(y) ?? 0)),
    });
  }
  return out;
}

/** Channels the operation families can touch — reserved domains are
 * read-only in the workspace (same EDITABLE_DOMAINS boundary). */
const OPERATIONAL = new Set(["clip_local", "source_content"]);

/** Build the versioned clipboard payload from the committed
 * selection. Returns the payload, or a refusal reason string —
 * ambiguity is disclosed, never silently quantized. */
export function buildClipboard(
  clip: TimelineClip,
  detail: Pick<TimelineDetail, "fps_num" | "fps_den">,
  refs: readonly KeyRef[],
): AnimClipboardData | string {
  const byChan = new Map<string, string[]>();
  for (const r of refs) {
    const arr = byChan.get(r.channelId) ?? [];
    arr.push(r.keyId);
    byChan.set(r.channelId, arr);
  }
  if (!byChan.size) return "nothing selected to copy";
  const channels: ClipboardChannel[] = [];
  let count = 0;
  for (const [channelId, keyIds] of byChan) {
    const ch: AnimChannelRow | null = chanById(clip, channelId);
    if (!ch) return `channel ${channelId} is no longer on the clip`;
    if (!OPERATIONAL.has(ch.time_domain)) {
      return `channel ${ch.param} uses reserved domain ` +
        `'${ch.time_domain}' — its keys are not copyable`;
    }
    const sel = ch.keys.filter((k) => keyIds.includes(k.id));
    if (!sel.length) {
      return `channel ${ch.param}: selected keys are no longer ` +
        "present — refresh the selection";
    }
    const ordered = [...sel].sort((a, b) => a.frame - b.frame);
    const base = ordered[0].frame;
    const keys: ClipboardKey[] = ordered.map((k) => ({
      dt: k.frame - base,
      value: k.value,
      interp: k.interp,
      ...(k.curve
        ? { curve: k.curve as Record<string, unknown> }
        : {}),
    }));
    count += keys.length;
    const src = ch.time_domain === "clip_local"
      ? { fps_num: detail.fps_num, fps_den: detail.fps_den }
      : { fps_num: clip.src_fps_num, fps_den: clip.src_fps_den };
    channels.push({
      param: ch.param,
      time_domain: ch.time_domain as ClipboardChannel["time_domain"],
      ...src, keys });
  }
  channels.sort((a, b) =>
    Object.keys(PARAMS).indexOf(a.param)
    - Object.keys(PARAMS).indexOf(b.param));
  return { version: CLIPBOARD_VERSION, channels,
           source_clip_id: clip.id, key_count: count };
}

/** The declared-domain display coordinate of a key — the coordinate
 * family parameters (paste at_frame, pivot frames) are expressed in:
 * clip-local frames for clip_local channels, absolute source frames
 * for source_content channels. Mixed-domain selections share the
 * clip-local display frame (the playhead semantic). */
export const keyDeclCoord = (ch: AnimChannelRow, stored: number) =>
  ch.time_domain === "source_content" ? stored
    : stored + ch.origin_tl_frames;

/** First/last DISPLAYED clip-local frames of the selection (for pivot
 * defaults and duplicate-offset suggestions). */
export function selectionSpan(
  clip: TimelineClip, refs: readonly KeyRef[],
): { first: number; last: number } | null {
  let lo = Infinity, hi = -Infinity;
  for (const r of refs) {
    const ch = chanById(clip, r.channelId);
    const k = ch?.keys.find((x) => x.id === r.keyId);
    if (!ch || !k) continue;
    const d = ch.time_domain === "clip_local"
      ? k.frame + ch.origin_tl_frames : k.frame;
    lo = Math.min(lo, d); hi = Math.max(hi, d);
  }
  return lo === Infinity ? null : { first: lo, last: hi };
}

/** "Duplicate with offset" — the paste family applied to the copied
 * selection, placed at first-selected + offset frames. */
export function duplicateOp(
  clip: TimelineClip,
  detail: Pick<TimelineDetail, "fps_num" | "fps_den">,
  refs: readonly KeyRef[], offsetFrames: number, replace?: boolean,
): AnimOp | string {
  const span = selectionSpan(clip, refs);
  if (!span) return "nothing selected to duplicate";
  const data = buildClipboard(clip, detail, refs);
  if (typeof data === "string") return data;
  return opAnimTransform(clip.id, {
    family: "paste", data: data as unknown as Record<string, unknown>,
    atFrame: span.first + offsetFrames, frameDomain: "clip_local",
    ...(replace ? { replace } : {}),
  });
}
