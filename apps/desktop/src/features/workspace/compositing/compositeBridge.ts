/** AVEP-4-I5 — governed compositing command bridge.
 *
 * Typed client for the canonical timeline.composite.* command family:
 * set (create-or-update the layer), matte (bind/replace/clear),
 * ops (bounded atomic batch) and reset (remove the row → inert
 * neutral state). Timeline-state commands — pinned by
 * expected_timeline, undoable, transactional; every mutation rides
 * the UCC path — previewCommand → approval → commitCommand; the
 * backend planner is the authority and its 422s surface verbatim.
 *
 * The layer contract is composite/v1: enabled / blend_mode / locked /
 * matte{mode, source_clip_id}. Canonical opacity stays on the
 * transform channel, visibility stays on the track, ordering stays
 * on track position — this bridge never invents a competing
 * authority for them (the workspace routes those controls through
 * the existing timeline.* commands).
 */

import { commitCommand, previewCommand } from "../../../api/commands";
import type {
  CommandProposal, CompositeBlendMode, CompositeMatteMode,
  TimelineDetail,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";
import { pinTimeline } from "../anim/animBridge";

export const COMPOSITE_COMMAND_TYPES = [
  "timeline.composite.set", "timeline.composite.matte",
  "timeline.composite.ops", "timeline.composite.reset",
] as const;
export type CompositeCommandType =
  (typeof COMPOSITE_COMMAND_TYPES)[number];

/** Staged composite-op names (composite_store.COMPOSITE_OP_NAMES). */
export type CompositeOpName =
  | "composite.enable" | "composite.blend" | "composite.lock"
  | "composite.matte" | "composite.reset";

export const COMPOSITE_BATCH_MAX_OPS = 32;
export type CompositeOp = Record<string, unknown> & {
  op: CompositeOpName };

export const COMPOSITE_BLEND_MODES: readonly CompositeBlendMode[] = [
  "normal", "multiply", "screen", "overlay",
  "darken", "lighten", "add", "difference",
];
export const COMPOSITE_MATTE_MODES: readonly CompositeMatteMode[] = [
  "none", "alpha", "alpha_inv", "luma", "luma_inv",
];

/* ── payloads ────────────────────────────────────────────────────── */

export const setLayerPayload = (f: {
  detail: TimelineDetail;
  clipId: string;
  enabled?: boolean;
  blendMode?: CompositeBlendMode;
  locked?: boolean;
}): Record<string, unknown> => ({
  timeline_id: f.detail.id,
  clip_id: f.clipId,
  ...(f.enabled !== undefined ? { enabled: f.enabled } : {}),
  ...(f.blendMode !== undefined ? { blend_mode: f.blendMode } : {}),
  ...(f.locked !== undefined ? { locked: f.locked } : {}),
  ...pinTimeline(f.detail),
});

export const mattePayload = (f: {
  detail: TimelineDetail;
  clipId: string;
  mode: CompositeMatteMode;
  sourceClipId?: string | null;
}): Record<string, unknown> => ({
  timeline_id: f.detail.id,
  clip_id: f.clipId,
  mode: f.mode,
  ...(f.mode !== "none" && f.sourceClipId != null
    ? { source_clip_id: f.sourceClipId } : {}),
  ...pinTimeline(f.detail),
});

export const compositeOpsPayload = (f: {
  detail: TimelineDetail;
  clipId: string;
  ops: CompositeOp[];
}): Record<string, unknown> => ({
  timeline_id: f.detail.id,
  clip_id: f.clipId,
  operations: f.ops,
  ...pinTimeline(f.detail),
});

export const resetLayerPayload = (f: {
  detail: TimelineDetail;
  clipId: string;
}): Record<string, unknown> => ({
  timeline_id: f.detail.id,
  clip_id: f.clipId,
  ...pinTimeline(f.detail),
});

/* ── preview / commit ────────────────────────────────────────────── */

export async function previewComposite(
  projectId: string, commandType: CompositeCommandType,
  payload: Record<string, unknown>,
): Promise<CommandProposal> {
  return previewCommand(projectId, commandType, payload);
}

export async function commitComposite(
  projectId: string, commandType: CompositeCommandType,
  payload: Record<string, unknown>,
) {
  const rev = useApp.getState().currentProject()?.revision ?? 0;
  return commitCommand(projectId, rev, commandType, payload, "timeline");
}

/* ── op builders (normalized staged-op form) ─────────────────────── */

export const opCompositeEnable = (clipId: string, enabled: boolean)
    : CompositeOp =>
  ({ op: "composite.enable", clip_id: clipId, enabled });
export const opCompositeBlend = (
    clipId: string, blendMode: CompositeBlendMode): CompositeOp =>
  ({ op: "composite.blend", clip_id: clipId, blend_mode: blendMode });
export const opCompositeLock = (clipId: string, locked: boolean)
    : CompositeOp =>
  ({ op: "composite.lock", clip_id: clipId, locked });
export const opCompositeMatte = (f: {
  clipId: string;
  mode: CompositeMatteMode;
  sourceClipId?: string | null;
}): CompositeOp => ({
  op: "composite.matte", clip_id: f.clipId, mode: f.mode,
  ...(f.mode !== "none" && f.sourceClipId != null
    ? { source_clip_id: f.sourceClipId } : {}),
});
export const opCompositeReset = (clipId: string): CompositeOp =>
  ({ op: "composite.reset", clip_id: clipId });
