/** AVEP-4-I2 — governed mask command bridge.
 *
 * Typed client for the canonical mask.* command family:
 * create/update/duplicate/delete/reorder plus the staged-op batch
 * mask.ops — a mask is a clip-scoped maskshape/v1 row revisioned
 * like the camera/track libraries (expected_mask_revision pins the
 * staged doc). mask.ops stages the canonical op names (geometry.set,
 * key.*, props.set, bind/unbind/binding.update, correct, enable)
 * against the mask document. Every mutation rides the UCC path —
 * previewCommand → approval → commitCommand; the backend planner is
 * the authority and its 422s surface verbatim.
 *
 * Masks are created ENABLED=false-free by payload but apply to the
 * clip's alpha only when enabled — enable/disable is itself a
 * governed op so an approval always precedes live mask state.
 * Geometry lives in SOURCE coordinate space; the panel never
 * presents editing coordinates as source imagery.
 */

import { commitCommand, previewCommand } from "../../../api/commands";
import type { CommandProposal } from "../../../api/types";
import { useApp } from "../../../stores/appStore";

export const MASK_COMMAND_TYPES = [
  "mask.create", "mask.update", "mask.duplicate", "mask.delete",
  "mask.ops", "mask.reorder",
] as const;
export type MaskCommandType = (typeof MASK_COMMAND_TYPES)[number];

/** Staged mask-op names (mask_store._OPS_SCHEMA). Inside an ops
 * entry "op" is the operation name; the mask's combine operation is
 * addressed as the props.set field "combine". */
export type MaskOpName =
  | "geometry.set" | "key.add" | "key.update" | "key.move"
  | "key.delete" | "props.set" | "bind" | "unbind"
  | "binding.update" | "correct" | "enable";

export const MASK_BATCH_MAX_OPS = 64;
export type MaskOp = Record<string, unknown> & { op: MaskOpName };

export type MaskShape = Record<string, unknown> & { kind: string };

/* ── payloads ────────────────────────────────────────────────────── */

export const createMaskPayload = (f: {
  clipId: string;
  shape: MaskShape;
  name?: string;
  position?: number;
  enabled?: boolean;
  opacity?: number;
  feather?: number;
  expansion?: number;
  inverted?: boolean;
  combine?: "add" | "subtract" | "intersect";
  animation?: Record<string, unknown>;
  binding?: Record<string, unknown>;
}): Record<string, unknown> => ({
  clip_id: f.clipId,
  shape: f.shape,
  ...(f.name !== undefined ? { name: f.name } : {}),
  ...(f.position !== undefined ? { position: f.position } : {}),
  ...(f.enabled !== undefined ? { enabled: f.enabled } : {}),
  ...(f.opacity !== undefined ? { opacity: f.opacity } : {}),
  ...(f.feather !== undefined ? { feather: f.feather } : {}),
  ...(f.expansion !== undefined ? { expansion: f.expansion } : {}),
  ...(f.inverted !== undefined ? { inverted: f.inverted } : {}),
  ...(f.combine !== undefined ? { op: f.combine } : {}),
  ...(f.animation !== undefined ? { animation: f.animation } : {}),
  ...(f.binding !== undefined ? { binding: f.binding } : {}),
});

export const updateMaskPayload = (f: {
  maskId: string;
  name?: string;
  enabled?: boolean;
  shape?: MaskShape;
  opacity?: number;
  feather?: number;
  expansion?: number;
  inverted?: boolean;
  combine?: "add" | "subtract" | "intersect";
  animation?: Record<string, unknown>;
  binding?: Record<string, unknown>;
  expectedMaskRevision?: number;
}): Record<string, unknown> => ({
  mask_id: f.maskId,
  ...(f.name !== undefined ? { name: f.name } : {}),
  ...(f.enabled !== undefined ? { enabled: f.enabled } : {}),
  ...(f.shape !== undefined ? { shape: f.shape } : {}),
  ...(f.opacity !== undefined ? { opacity: f.opacity } : {}),
  ...(f.feather !== undefined ? { feather: f.feather } : {}),
  ...(f.expansion !== undefined ? { expansion: f.expansion } : {}),
  ...(f.inverted !== undefined ? { inverted: f.inverted } : {}),
  ...(f.combine !== undefined ? { op: f.combine } : {}),
  ...(f.animation !== undefined ? { animation: f.animation } : {}),
  ...(f.binding !== undefined ? { binding: f.binding } : {}),
  ...(f.expectedMaskRevision !== undefined
    ? { expected_mask_revision: f.expectedMaskRevision } : {}),
});

export const duplicateMaskPayload = (
  maskId: string, name?: string,
): Record<string, unknown> => ({
  mask_id: maskId,
  ...(name !== undefined ? { name } : {}),
});

export const deleteMaskPayload = (
  maskId: string, expectedMaskRevision?: number,
): Record<string, unknown> => ({
  mask_id: maskId,
  ...(expectedMaskRevision !== undefined
    ? { expected_mask_revision: expectedMaskRevision } : {}),
});

export const maskOpsPayload = (f: {
  maskId: string; ops: MaskOp[]; expectedMaskRevision?: number;
}): Record<string, unknown> => ({
  mask_id: f.maskId, operations: f.ops,
  ...(f.expectedMaskRevision !== undefined
    ? { expected_mask_revision: f.expectedMaskRevision } : {}),
});

export const maskReorderPayload = (f: {
  clipId: string; maskIds: string[];
}): Record<string, unknown> => ({
  clip_id: f.clipId, mask_ids: f.maskIds,
});

/* ── preview / commit ────────────────────────────────────────────── */

export async function previewMask(
  projectId: string, commandType: MaskCommandType,
  payload: Record<string, unknown>,
): Promise<CommandProposal> {
  return previewCommand(projectId, commandType, payload);
}

export async function commitMask(
  projectId: string, commandType: MaskCommandType,
  payload: Record<string, unknown>,
) {
  const rev = useApp.getState().currentProject()?.revision ?? 0;
  return commitCommand(projectId, rev, commandType, payload, "timeline");
}

/* ── op builders (normalized staged-op form) ─────────────────────── */

export const opGeometrySet = (shape: MaskShape): MaskOp =>
  ({ op: "geometry.set", shape });
export const opPropsSet = (f: {
  opacity?: number; feather?: number; expansion?: number;
  inverted?: boolean; combine?: "add" | "subtract" | "intersect";
  name?: string;
}): MaskOp => ({
  op: "props.set",
  ...(f.opacity !== undefined ? { opacity: f.opacity } : {}),
  ...(f.feather !== undefined ? { feather: f.feather } : {}),
  ...(f.expansion !== undefined ? { expansion: f.expansion } : {}),
  ...(f.inverted !== undefined ? { inverted: f.inverted } : {}),
  ...(f.combine !== undefined ? { combine: f.combine } : {}),
  ...(f.name !== undefined ? { name: f.name } : {}) });
export const opEnable = (value: boolean): MaskOp =>
  ({ op: "enable", value });
export const opBind = (f: {
  trackId: string;
  refFrame?: number;
  refPos?: [number, number];
  refRect?: [number, number, number, number];
  offset?: [number, number];
  mode?: "transform" | "region";
  confidenceMin?: number;
  lostPolicy?: "hold_last" | "use_authored" | "refuse";
  expectedTrackRevision?: number;
}): MaskOp => ({
  op: "bind", track_id: f.trackId,
  ...(f.refFrame !== undefined ? { ref_frame: f.refFrame } : {}),
  ...(f.refPos !== undefined ? { ref_pos: f.refPos } : {}),
  ...(f.refRect !== undefined ? { ref_rect: f.refRect } : {}),
  ...(f.offset !== undefined ? { offset: f.offset } : {}),
  ...(f.mode !== undefined ? { mode: f.mode } : {}),
  ...(f.confidenceMin !== undefined
    ? { confidence_min: f.confidenceMin } : {}),
  ...(f.lostPolicy !== undefined ? { lost_policy: f.lostPolicy } : {}),
  ...(f.expectedTrackRevision !== undefined
    ? { expected_track_revision: f.expectedTrackRevision } : {}) });
export const opUnbind = (): MaskOp => ({ op: "unbind" });
export const opBindingUpdate = (f: {
  refFrame?: number; refPos?: [number, number];
  refRect?: [number, number, number, number];
  offset?: [number, number]; mode?: string;
  confidenceMin?: number;
  lostPolicy?: "hold_last" | "use_authored" | "refuse";
}): MaskOp => ({
  op: "binding.update",
  ...(f.refFrame !== undefined ? { ref_frame: f.refFrame } : {}),
  ...(f.refPos !== undefined ? { ref_pos: f.refPos } : {}),
  ...(f.refRect !== undefined ? { ref_rect: f.refRect } : {}),
  ...(f.offset !== undefined ? { offset: f.offset } : {}),
  ...(f.mode !== undefined ? { mode: f.mode } : {}),
  ...(f.confidenceMin !== undefined
    ? { confidence_min: f.confidenceMin } : {}),
  ...(f.lostPolicy !== undefined ? { lost_policy: f.lostPolicy } : {}) });
export const opKeyAdd = (f: {
  channel: "geometry" | "opacity" | "feather" | "expansion";
  frame: number; id: string;
  interp?: string; easing?: Record<string, unknown>;
  origin?: string; shape?: MaskShape; value?: number;
}): MaskOp => ({
  op: "key.add", channel: f.channel, frame: f.frame, id: f.id,
  ...(f.interp !== undefined ? { interp: f.interp } : {}),
  ...(f.easing !== undefined ? { easing: f.easing } : {}),
  ...(f.origin !== undefined ? { origin: f.origin } : {}),
  ...(f.shape !== undefined ? { shape: f.shape } : {}),
  ...(f.value !== undefined ? { value: f.value } : {}) });
export const opKeyUpdate = (f: {
  channel: string; keyId: string; interp?: string;
  easing?: Record<string, unknown> | null;
  shape?: MaskShape; value?: number;
}): MaskOp => ({
  op: "key.update", channel: f.channel, key_id: f.keyId,
  ...(f.interp !== undefined ? { interp: f.interp } : {}),
  ...(f.easing !== undefined ? { easing: f.easing } : {}),
  ...(f.shape !== undefined ? { shape: f.shape } : {}),
  ...(f.value !== undefined ? { value: f.value } : {}) });
export const opKeyMove = (f: {
  channel: string; keyId: string; toFrame: number;
}): MaskOp => ({ op: "key.move", channel: f.channel,
                  key_id: f.keyId, to_frame: f.toFrame });
export const opKeyDelete = (f: {
  channel: string; keyId: string;
}): MaskOp => ({ op: "key.delete", channel: f.channel,
                  key_id: f.keyId });
export const opCorrect = (f: {
  frame: number; shape: MaskShape; id?: string;
}): MaskOp => ({ op: "correct", frame: f.frame, shape: f.shape,
                  ...(f.id !== undefined ? { id: f.id } : {}) });
