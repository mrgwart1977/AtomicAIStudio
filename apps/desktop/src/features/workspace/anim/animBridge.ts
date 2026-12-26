/** AVEP-1-I4 — governed animation command bridge.
 *
 * Typed client for the nine I3 command types (timeline.transform.set/
 * reset, timeline.anim.set/delete/move/enable/reset/interp,
 * timeline.anim.batch). Every mutation rides the UCC path —
 * previewCommand → approval → commitCommand — with the timeline
 * revision pinned via expected_timeline so a stale edit view refuses
 * rather than overwriting a concurrent change. The bridge performs NO
 * validation of its own beyond payload shape: the backend planner is
 * the authority, and its 422s surface verbatim.
 *
 * Frame conventions (anim_store): a clip_local channel's request frame
 * is the displayed clip-local frame g (playhead − clip.start_frames);
 * the stored channel frame is g − origin_tl_frames. A source_content
 * channel's request frame is the absolute source frame. Preview's
 * resolved_anim.operations reports the resolved stored frame/domain.
 */

import { commitCommand, previewCommand } from "../../../api/commands";
import type {
  AnimChannelRow, AnimEffect, ClipAnimState, CommandProposal,
  TimelineClip, TimelineDetail,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";
import {
  evaluate, NEUTRAL, PARAMS, type Channel, type InterpMode,
  type Keyframe, type TimeDomain,
} from "./animEval";

export const ANIM_COMMAND_TYPES = [
  "timeline.transform.set", "timeline.transform.reset",
  "timeline.anim.set", "timeline.anim.delete",
  "timeline.anim.move", "timeline.anim.enable",
  "timeline.anim.reset", "timeline.anim.interp",
  "timeline.anim.curve",
  // AVEP-2-I3 — governed advanced keyframe-operation command.
  "timeline.anim.transform",
  "timeline.anim.batch",
  // AVEP-2-I4 — governed preset application + library management.
  "timeline.anim.preset_apply",
  "anim.preset.create", "anim.preset.update", "anim.preset.duplicate",
  "anim.preset.favorite", "anim.preset.delete",
] as const;
export type AnimCommandType = (typeof ANIM_COMMAND_TYPES)[number];

/** Staged-op names (anim_store._OP_FIELDS keys) the batch surface and
 * single commands share — the single-command surface embeds the same
 * fields flat in the command payload. */
export type AnimOpName =
  | "transform.set" | "transform.reset"
  | "anim.set" | "anim.delete" | "anim.move"
  | "anim.enable" | "anim.reset" | "anim.interp" | "anim.curve"
  | "anim.transform" | "anim.preset_apply";

export const COMMAND_FOR_OP: Record<AnimOpName, AnimCommandType> = {
  "transform.set": "timeline.transform.set",
  "transform.reset": "timeline.transform.reset",
  "anim.set": "timeline.anim.set",
  "anim.delete": "timeline.anim.delete",
  "anim.move": "timeline.anim.move",
  "anim.enable": "timeline.anim.enable",
  "anim.reset": "timeline.anim.reset",
  "anim.interp": "timeline.anim.interp",
  "anim.curve": "timeline.anim.curve",
  "anim.transform": "timeline.anim.transform",
  "anim.preset_apply": "timeline.anim.preset_apply",
};

/** Domains the command surface can edit (I2 boundary — composition and
 * normalized rows are read-only in the workspace). */
export const EDITABLE_DOMAINS = new Set(["clip_local", "source_content"]);
export const PARAM_NAMES = Object.keys(PARAMS);

/** I3 hard limit — the batch command rejects > 128 ops; the surface
 * caps the staged queue at the same bound instead of previewing a
 * batch that can never commit. */
export const BATCH_MAX_OPS = 128;

export type AnimOp = Record<string, unknown> & { op: AnimOpName };

/* ── op builders (normalized staged-op form) ─────────────────────── */

export const opTransformSet = (clipId: string,
                               values: Record<string, number>): AnimOp =>
  ({ op: "transform.set", clip_id: clipId, values });
export const opTransformReset = (clipId: string,
                                 params: string[]): AnimOp =>
  ({ op: "transform.reset", clip_id: clipId, params });
export const opAnimSet = (clipId: string, f: {
  param?: string; channelId?: string; keyId?: string; frame?: number;
  frameDomain?: string; value?: number; interp?: string;
  replace?: boolean;
}): AnimOp => ({
  op: "anim.set", clip_id: clipId,
  ...(f.param !== undefined ? { param: f.param } : {}),
  ...(f.channelId !== undefined ? { channel_id: f.channelId } : {}),
  ...(f.keyId !== undefined ? { key_id: f.keyId } : {}),
  ...(f.frame !== undefined ? { frame: f.frame } : {}),
  ...(f.frameDomain !== undefined ? { frame_domain: f.frameDomain } : {}),
  ...(f.value !== undefined ? { value: f.value } : {}),
  ...(f.interp !== undefined ? { interp: f.interp } : {}),
  ...(f.replace !== undefined ? { replace: f.replace } : {}),
});
export const opAnimDelete = (clipId: string, f: {
  param?: string; channelId?: string; keyId: string;
}): AnimOp => ({
  op: "anim.delete", clip_id: clipId,
  ...(f.param !== undefined ? { param: f.param } : {}),
  ...(f.channelId !== undefined ? { channel_id: f.channelId } : {}),
  key_id: f.keyId,
});
export const opAnimMove = (clipId: string, f: {
  param?: string; channelId?: string; keyId: string; frame: number;
  frameDomain?: string; value?: number; interp?: string;
  replace?: boolean;
}): AnimOp => ({
  op: "anim.move", clip_id: clipId,
  ...(f.param !== undefined ? { param: f.param } : {}),
  ...(f.channelId !== undefined ? { channel_id: f.channelId } : {}),
  key_id: f.keyId, frame: f.frame,
  ...(f.frameDomain !== undefined ? { frame_domain: f.frameDomain } : {}),
  ...(f.value !== undefined ? { value: f.value } : {}),
  ...(f.interp !== undefined ? { interp: f.interp } : {}),
  ...(f.replace !== undefined ? { replace: f.replace } : {}),
});
export const opAnimEnable = (clipId: string, f: {
  param?: string; channelId?: string; enabled: boolean;
}): AnimOp => ({
  op: "anim.enable", clip_id: clipId,
  ...(f.param !== undefined ? { param: f.param } : {}),
  ...(f.channelId !== undefined ? { channel_id: f.channelId } : {}),
  enabled: f.enabled,
});
export const opAnimReset = (clipId: string, f: {
  param?: string; channelId?: string; clearKeys?: boolean;
  resetStatic?: boolean; removeChannel?: boolean;
}): AnimOp => ({
  op: "anim.reset", clip_id: clipId,
  ...(f.param !== undefined ? { param: f.param } : {}),
  ...(f.channelId !== undefined ? { channel_id: f.channelId } : {}),
  ...(f.clearKeys !== undefined ? { clear_keys: f.clearKeys } : {}),
  ...(f.resetStatic !== undefined ? { reset_static: f.resetStatic } : {}),
  ...(f.removeChannel !== undefined
    ? { remove_channel: f.removeChannel } : {}),
});
export const opAnimInterp = (clipId: string, f: {
  param?: string; channelId?: string; keyId?: string; interp: string;
}): AnimOp => ({
  op: "anim.interp", clip_id: clipId,
  ...(f.param !== undefined ? { param: f.param } : {}),
  ...(f.channelId !== undefined ? { channel_id: f.channelId } : {}),
  ...(f.keyId !== undefined ? { key_id: f.keyId } : {}),
  interp: f.interp,
});
/** AVEP-2-I1 — per-endpoint tangent editing / easing / linkage /
 *  reset on a key's curve metadata. Exactly one action per op:
 *  in/out side edits, easing, link or reset. */
export const opAnimCurve = (clipId: string, f: {
  param?: string; channelId?: string; keyId: string;
  in?: Record<string, unknown>; out?: Record<string, unknown>;
  easing?: string; link?: boolean; reset?: boolean;
}): AnimOp => ({
  op: "anim.curve", clip_id: clipId,
  ...(f.param !== undefined ? { param: f.param } : {}),
  ...(f.channelId !== undefined ? { channel_id: f.channelId } : {}),
  key_id: f.keyId,
  ...(f.in !== undefined ? { in: f.in } : {}),
  ...(f.out !== undefined ? { out: f.out } : {}),
  ...(f.easing !== undefined ? { easing: f.easing } : {}),
  ...(f.link !== undefined ? { link: f.link } : {}),
  ...(f.reset !== undefined ? { reset: f.reset } : {}),
});

/** AVEP-2-I3 — the six advanced keyframe operation families of the
 * shared authoritative planner (anim_transform). One op = one clip +
 * one family; `targets` name the affected channel key sets by
 * canonical identity. The planner validates the FINAL simultaneous
 * arrangement — collisions, domain and tangent rules surface as real
 * 422s at preview exactly as commit would. */
export type TransformFamily =
  | "scale" | "reverse" | "stagger" | "distribute" | "ripple"
  | "paste";

export interface TransformTarget {
  param?: string; channelId?: string; keyIds: string[]; group?: number;
}

export interface TransformFields {
  family: TransformFamily;
  targets?: TransformTarget[];
  /** scale — positive finite factor; decimals are sent verbatim (the
   * backend maps them to exact rationals). */
  factor?: number;
  /** scale — {kind: "first"|"last"|"center"} or
   * {kind: "frame", frame: <declared-domain frame>}. */
  pivot?: { kind: "first" | "last" | "center" | "frame"; frame?: number };
  /** "round" adopts reviewed nearest-frame placement when exact
   * integer placement is impossible; absent, non-integral maps are
   * refused. */
  rounding?: "round";
  interval?: number;       // stagger — per-group frame offset
  direction?: "forward" | "backward";
  start?: number;          // stagger — leading offset before groups
  delta?: number;          // ripple — nonzero frame shift
  includeSubsequent?: boolean;  // ripple — default true
  atFrame?: number;        // paste — declared-domain position
  frameDomain?: string;    // explicit domain override for frames
  data?: Record<string, unknown>;  // paste — versioned clipboard
  map?: { source_param: string; target_param?: string }[];
  replace?: boolean;
}

/** AVEP-2-I4 — governed preset application fields. `atFrame` is a
 * clip-local displayed frame (the template's u=0 lands there);
 * `duration` retargets the template duration in target clip-local
 * frames — non-integral offset maps refuse under 'exact' unless
 * `rounding: "round"` explicitly adopts disclosed nearest-frame
 * placement. `params` bind the preset's declared parameter schema;
 * `presetRevision` pins the library definition the preview saw. */
export interface PresetApplyFields {
  presetId: string;
  atFrame: number;
  duration?: number;
  intensity?: number;
  direction?: "forward" | "reverse";
  rounding?: "round";
  replace?: boolean;
  params?: Record<string, number>;
  excludeParams?: string[];
  presetRevision?: number;
  map?: { source_param: string; target_param?: string }[];
}

export const opPresetApply = (clipId: string,
                              f: PresetApplyFields): AnimOp => ({
  op: "anim.preset_apply", clip_id: clipId, preset_id: f.presetId,
  at_frame: f.atFrame,
  ...(f.duration !== undefined ? { duration: f.duration } : {}),
  ...(f.intensity !== undefined ? { intensity: f.intensity } : {}),
  ...(f.direction !== undefined ? { direction: f.direction } : {}),
  ...(f.rounding !== undefined ? { rounding: f.rounding } : {}),
  ...(f.replace !== undefined ? { replace: f.replace } : {}),
  ...(f.params !== undefined ? { params: f.params } : {}),
  ...(f.excludeParams !== undefined
    ? { exclude_params: f.excludeParams } : {}),
  ...(f.presetRevision !== undefined
    ? { preset_revision: f.presetRevision } : {}),
  ...(f.map !== undefined ? { map: f.map } : {}),
});

export const opAnimTransform = (clipId: string,
                                f: TransformFields): AnimOp => ({
  op: "anim.transform", clip_id: clipId, family: f.family,
  ...(f.targets !== undefined
    ? { targets: f.targets.map((t) => ({
        ...(t.param !== undefined ? { param: t.param } : {}),
        ...(t.channelId !== undefined ? { channel_id: t.channelId } : {}),
        key_ids: t.keyIds,
        ...(t.group !== undefined ? { group: t.group } : {}),
      })) }
    : {}),
  ...(f.factor !== undefined ? { factor: f.factor } : {}),
  ...(f.pivot !== undefined ? { pivot: f.pivot } : {}),
  ...(f.rounding !== undefined ? { rounding: f.rounding } : {}),
  ...(f.interval !== undefined ? { interval: f.interval } : {}),
  ...(f.direction !== undefined ? { direction: f.direction } : {}),
  ...(f.start !== undefined ? { start: f.start } : {}),
  ...(f.delta !== undefined ? { delta: f.delta } : {}),
  ...(f.includeSubsequent !== undefined
    ? { include_subsequent: f.includeSubsequent } : {}),
  ...(f.atFrame !== undefined ? { at_frame: f.atFrame } : {}),
  ...(f.frameDomain !== undefined ? { frame_domain: f.frameDomain } : {}),
  ...(f.data !== undefined ? { data: f.data } : {}),
  ...(f.map !== undefined ? { map: f.map } : {}),
  ...(f.replace !== undefined ? { replace: f.replace } : {}),
});

/* ── payload / pin ───────────────────────────────────────────────── */

export const pinTimeline = (detail: TimelineDetail) => ({
  expected_timeline: { id: detail.id, revision: detail.revision },
});

/** Command payload for a single staged op — op fields flat, envelope
 * carrying the timeline pin. The `op` discriminator itself is not a
 * command field. */
export function commandPayload(
  op: AnimOp, detail: TimelineDetail,
): Record<string, unknown> {
  const { op: _name, ...fields } = op;
  return { timeline_id: detail.id, ...fields, ...pinTimeline(detail) };
}

export function batchPayload(
  ops: AnimOp[], detail: TimelineDetail,
): Record<string, unknown> {
  return {
    timeline_id: detail.id,
    operations: ops,
    ...pinTimeline(detail),
  };
}

/** 422 "timeline changed since preview" / stale-revision refusals —
 * the surface offers a refresh, never silently retries. Accepts the
 * thrown error or its extracted message. */
export function isStaleError(e: unknown): boolean {
  const msg = e instanceof Error ? e.message : String(e);
  return /stale|revision|expected|re-preview|changed since/i.test(msg);
}

export async function previewOp(
  projectId: string, op: AnimOp, detail: TimelineDetail,
): Promise<CommandProposal> {
  return previewCommand(
    projectId, COMMAND_FOR_OP[op.op], commandPayload(op, detail));
}

export async function previewBatch(
  projectId: string, ops: AnimOp[], detail: TimelineDetail,
): Promise<CommandProposal> {
  return previewCommand(
    projectId, "timeline.anim.batch", batchPayload(ops, detail));
}

/** Commit a single staged op against the live project revision. */
export async function commitOp(
  projectId: string, op: AnimOp, detail: TimelineDetail,
) {
  const rev = useApp.getState().currentProject()?.revision ?? 0;
  return commitCommand(projectId, rev, COMMAND_FOR_OP[op.op],
    commandPayload(op, detail), "timeline");
}

export async function commitBatch(
  projectId: string, ops: AnimOp[], detail: TimelineDetail,
) {
  const rev = useApp.getState().currentProject()?.revision ?? 0;
  return commitCommand(projectId, rev, "timeline.anim.batch",
    batchPayload(ops, detail), "timeline");
}

/** I5 — one call for "preview these ops": a single op previews as its
 * own command; several ops preview as one atomic anim.batch (the same
 * 128-op bound the I3 contract enforces — the caller refuses bigger
 * queues before staging). */
export async function previewOps(
  projectId: string, ops: AnimOp[], detail: TimelineDetail,
): Promise<CommandProposal> {
  if (ops.length === 1) return previewOp(projectId, ops[0], detail);
  return previewBatch(projectId, ops, detail);
}

/** I5 — matching commit path: single op → its command; several → the
 * one-atomic-unit batch. */
export async function commitOps(
  projectId: string, ops: AnimOp[], detail: TimelineDetail,
) {
  if (ops.length === 1) return commitOp(projectId, ops[0], detail);
  return commitBatch(projectId, ops, detail);
}

/** I5 — a staged proposal is stale once the timeline it was previewed
 * against has advanced (committed edits change what approval would
 * apply). The pin lives in the envelope so every surface enforces the
 * same rule: a stale proposal requires a fresh preview, never a
 * commit. */
export function proposalStale(
  pending: { timelineRevision: number } | null | undefined,
  detail: TimelineDetail | null | undefined,
): boolean {
  if (!pending || !detail) return false;
  return detail.revision !== pending.timelineRevision;
}

/** Undo/redo ride the same pinned command path as the professional
 * surface — timeline.undo/redo honor expected_timeline. */
export async function commitUndoRedo(
  projectId: string, detail: TimelineDetail, dir: "undo" | "redo",
) {
  const rev = useApp.getState().currentProject()?.revision ?? 0;
  return commitCommand(projectId, rev, `timeline.${dir}`,
    { timeline_id: detail.id, ...pinTimeline(detail) }, "timeline");
}

/* ── frame mapping + evaluation (display ⇄ channel domain) ──────── */

/** Displayed clip-local frame for a timeline-frame playhead. */
export const clipLocalAt = (clip: TimelineClip, tlFrame: number) =>
  tlFrame - clip.start_frames;

/** Displayed clip-local position of a channel key — clip_local keys
 * display at stored + origin; source_content keys map the absolute
 * source frame back through the clip's in/out/fps (may be fractional —
 * display math only). Reserved domains return null (not displayable
 * in clip-local coordinates). */
export function keyDisplayFrame(
  ch: AnimChannelRow, storedFrame: number, clip: TimelineClip,
  tl: Pick<TimelineDetail, "fps_num" | "fps_den">,
): number | null {
  if (ch.time_domain === "clip_local") {
    return storedFrame + ch.origin_tl_frames;
  }
  if (ch.time_domain === "source_content") {
    return (storedFrame - clip.in_frame)
      * clip.src_fps_den * tl.fps_num
      / (clip.src_fps_num * tl.fps_den);
  }
  return null;
}

/** The channel-domain frame a displayed clip-local position maps to —
 * the frame `evaluate` is called at. Returns null when the mapping is
 * non-integral or the domain is reserved (honest "—" readout). */
export function channelEvalFrame(
  ch: AnimChannelRow, clipLocal: number, clip: TimelineClip,
  tl: Pick<TimelineDetail, "fps_num" | "fps_den">,
): number | null {
  if (ch.time_domain === "clip_local") {
    const f = clipLocal - ch.origin_tl_frames;
    return Number.isInteger(f) ? f : null;
  }
  if (ch.time_domain === "source_content") {
    const sf = clip.in_frame
      + clipLocal * clip.src_fps_num * tl.fps_den
      / (clip.src_fps_den * tl.fps_num);
    return Number.isInteger(sf) ? sf : null;
  }
  return null;
}

const toContractChannel = (ch: AnimChannelRow): Channel => ({
  param: ch.param,
  time_domain: ch.time_domain as TimeDomain,
  enabled: ch.enabled,
  static_value: ch.static_value,
  id: ch.id,
  keys: ch.keys.map((k): Keyframe => ({
    frame: k.frame, value: k.value,
    // Committed interp passes through verbatim — including "bezier"
    // (AVEP-2-I1) and any future mode the backend knows; evaluate()
    // refuses an unknown mode honestly rather than silently
    // re-interpreting it as linear.
    interp: k.interp as InterpMode,
    curve: (k.curve ?? undefined) as Keyframe["curve"],
  })),
});

/**
 * Resolved transform at a clip-local frame — mirrors the backend's
 * eval_clip_transform: clip_local channels evaluate at g − origin;
 * source_content channels evaluate at the mapped source frame
 * (non-integral → the static/default value, honestly labeled by the
 * caller via `unresolved`); reserved domains contribute static/default.
 */
export function evaluatedParams(
  anim: ClipAnimState | null | undefined,
  clip: TimelineClip, clipLocal: number,
  tl: Pick<TimelineDetail, "fps_num" | "fps_den">,
): { values: Record<string, number>; unresolved: string[] } {
  const values: Record<string, number> = { ...NEUTRAL };
  const unresolved: string[] = [];
  for (const ch of anim?.channels ?? []) {
    const spec = PARAMS[ch.param];
    if (!spec) continue;
    const f = channelEvalFrame(ch, clipLocal, clip, tl);
    if (f === null) {
      // Reserved domain or a non-integral source mapping — the only
      // defined contribution is the static/default value.
      values[ch.param] = ch.static_value ?? spec.default;
      if (ch.time_domain === "source_content" && ch.enabled && ch.keys.length) {
        unresolved.push(ch.param);
      }
      continue;
    }
    values[ch.param] = evaluate(toContractChannel(ch), f);
  }
  return { values, unresolved };
}

/** Human summary of one resolved_anim effect for the approval surface
 * — the planner's words, not re-interpreted semantics. */
export function describeEffect(eff: AnimEffect): string {
  const bits: string[] = [eff.op];
  if (eff.preset_id) {
    bits.push(`preset '${eff.preset_name ?? eff.preset_id}'` +
      ` r${eff.preset_revision ?? "?"} (${eff.preset_scope})`);
    if (eff.duration !== undefined) bits.push(`${eff.duration}f`);
    if (eff.direction === "reverse") bits.push("reversed");
    if (eff.intensity !== undefined && eff.intensity !== 1) {
      bits.push(`×${eff.intensity}`);
    }
    for (const t of eff.targets ?? []) {
      const tt = t as Record<string, unknown>;
      if (tt.param) {
        bits.push(`→ ${tt.param} +${tt.pasted_keys ?? 0}k` +
          (tt.channel_created ? " (new channel)" : "") +
          ((tt.displaced_key_ids as unknown[] | undefined)?.length
            ? ` −${(tt.displaced_key_ids as unknown[]).length} displaced`
            : ""));
      }
    }
    for (const d of eff.disclosures ?? []) bits.push(`· ${d}`);
    return bits.join(" ");
  }
  if (eff.family) bits.push(`[${eff.family}]`);
  if (eff.action) bits.push(eff.action.replace(/_/g, " "));
  if (eff.param) bits.push(`on ${eff.param}`);
  if (eff.key_id) bits.push(`key ${eff.key_id}`);
  if (eff.provisional_key) bits.push("(new key)");
  if (eff.resolved_frame !== undefined) {
    bits.push(`@ stored frame ${eff.resolved_frame}` +
      (eff.resolved_frame_domain ? ` ${eff.resolved_frame_domain}` : ""));
  }
  if (eff.displaced_key_id) {
    bits.push(`— displaces ${eff.displaced_key_id}`);
  }
  if (eff.destructive) bits.push("— destructive");
  if (eff.removed_keyframes) {
    bits.push(`(${eff.removed_keyframes} keyframes removed)`);
  }
  return bits.join(" ");
}
