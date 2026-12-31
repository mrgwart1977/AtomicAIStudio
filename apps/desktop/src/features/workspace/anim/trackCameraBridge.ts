/** AVEP-4-I3 — governed tracking-camera command bridge.
 *
 * Typed client for the five I3 binding command types:
 * trackcamera.create/update/duplicate/delete/ops — project entity
 * commands; a binding binds 1:1 to a camera row and is revisioned
 * like the camera/follow libraries (expected_binding_revision pins
 * the staged doc). trackcamera.ops stages the canonical tcam.* op
 * names against the binding's spec. Every mutation rides the UCC
 * path — previewCommand → approval → commitCommand; the backend
 * planner is the authority and its 422s surface verbatim.
 *
 * Bindings are created DISABLED (the follow convention): enable is a
 * separate governed op so an approval always precedes a live
 * tracking-camera configuration, and enabling refuses while the
 * camera carries an enabled follow (one automatic camera-motion
 * contribution per camera).
 */

import { commitCommand, previewCommand } from "../../../api/commands";
import type {
  CommandProposal, TrackCameraSpec, TrackCameraTarget,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";

export const TRACKCAMERA_COMMAND_TYPES = [
  "trackcamera.create", "trackcamera.update",
  "trackcamera.duplicate", "trackcamera.delete",
  "trackcamera.ops",
] as const;
export type TrackCameraCommandType =
  (typeof TRACKCAMERA_COMMAND_TYPES)[number];

/** Staged binding-op names (track_camera_store.TRACKCAMERA_OP_NAMES). */
export type TrackCameraOpName =
  | "tcam.enable" | "tcam.disable"
  | "tcam.targets" | "tcam.target.add" | "tcam.target.remove"
  | "tcam.target.weight" | "tcam.target.priority"
  | "tcam.target.required" | "tcam.target.anchor"
  | "tcam.target.repin"
  | "tcam.preset" | "tcam.anchor" | "tcam.offset"
  | "tcam.headroom" | "tcam.leadroom" | "tcam.safe_margins"
  | "tcam.strength"
  | "tcam.smooth" | "tcam.deadzone" | "tcam.damping"
  | "tcam.motion" | "tcam.axes"
  | "tcam.zoom"
  | "tcam.confidence"
  | "tcam.loss" | "tcam.revision_policy"
  | "tcam.window"
  | "tcam.override"
  | "tcam.reset";

export const TRACKCAMERA_BATCH_MAX_OPS = 128;
export const TRACKCAMERA_MAX_TARGETS = 32;
export type TrackCameraOp =
  Record<string, unknown> & { op: TrackCameraOpName };

/* ── payloads ────────────────────────────────────────────────────── */

export const createBindingPayload = (f: {
  cameraId: string; timelineId?: string | null;
  spec?: TrackCameraSpec; enabled?: boolean;
}): Record<string, unknown> => ({
  camera_id: f.cameraId,
  ...(f.timelineId !== undefined ? { timeline_id: f.timelineId } : {}),
  ...(f.spec !== undefined ? { spec: f.spec } : {}),
  ...(f.enabled !== undefined ? { enabled: f.enabled } : {}),
});

export const updateBindingPayload = (f: {
  bindingId: string; spec?: TrackCameraSpec; enabled?: boolean;
  timelineId?: string | null; expectedBindingRevision?: number;
}): Record<string, unknown> => ({
  binding_id: f.bindingId,
  ...(f.spec !== undefined ? { spec: f.spec } : {}),
  ...(f.enabled !== undefined ? { enabled: f.enabled } : {}),
  ...(f.timelineId !== undefined ? { timeline_id: f.timelineId } : {}),
  ...(f.expectedBindingRevision !== undefined
    ? { expected_binding_revision: f.expectedBindingRevision } : {}),
});

export const duplicateBindingPayload = (
  bindingId: string, cameraId: string,
): Record<string, unknown> => ({
  binding_id: bindingId, camera_id: cameraId,
});

export const deleteBindingPayload = (
  bindingId: string, expectedBindingRevision?: number,
): Record<string, unknown> => ({
  binding_id: bindingId,
  ...(expectedBindingRevision !== undefined
    ? { expected_binding_revision: expectedBindingRevision } : {}),
});

export const bindingOpsPayload = (f: {
  bindingId: string; ops: TrackCameraOp[];
  expectedBindingRevision?: number;
}): Record<string, unknown> => ({
  binding_id: f.bindingId, operations: f.ops,
  ...(f.expectedBindingRevision !== undefined
    ? { expected_binding_revision: f.expectedBindingRevision } : {}),
});

/* ── preview / commit ────────────────────────────────────────────── */

export async function previewBinding(
  projectId: string, commandType: TrackCameraCommandType,
  payload: Record<string, unknown>,
): Promise<CommandProposal> {
  return previewCommand(projectId, commandType, payload);
}

export async function commitBinding(
  projectId: string, commandType: TrackCameraCommandType,
  payload: Record<string, unknown>,
) {
  const rev = useApp.getState().currentProject()?.revision ?? 0;
  return commitCommand(projectId, rev, commandType, payload, "timeline");
}

/* ── op builders (normalized staged-op form) ─────────────────────── */

export const opTcamEnable = (): TrackCameraOp => ({ op: "tcam.enable" });
export const opTcamDisable = (): TrackCameraOp => ({ op: "tcam.disable" });
export const opTcamTargets = (
  targets: TrackCameraTarget[],
): TrackCameraOp => ({ op: "tcam.targets", targets });
export const opTcamTargetAdd = (f: {
  trackId: string; clipId?: string | null; weight?: number;
  priority?: number; required?: boolean;
  anchor?: { u: number; v: number }; trackRevision?: number | null;
}): TrackCameraOp => ({
  op: "tcam.target.add", track_id: f.trackId,
  ...(f.clipId !== undefined ? { clip_id: f.clipId } : {}),
  ...(f.weight !== undefined ? { weight: f.weight } : {}),
  ...(f.priority !== undefined ? { priority: f.priority } : {}),
  ...(f.required !== undefined ? { required: f.required } : {}),
  ...(f.anchor !== undefined ? { anchor: f.anchor } : {}),
  ...(f.trackRevision !== undefined
    ? { track_revision: f.trackRevision } : {}) });
export const opTcamTargetRemove = (trackId: string): TrackCameraOp =>
  ({ op: "tcam.target.remove", track_id: trackId });
export const opTcamTargetWeight = (
  trackId: string, weight: number,
): TrackCameraOp =>
  ({ op: "tcam.target.weight", track_id: trackId, weight });
export const opTcamTargetPriority = (
  trackId: string, priority: number,
): TrackCameraOp =>
  ({ op: "tcam.target.priority", track_id: trackId, priority });
export const opTcamTargetRequired = (
  trackId: string, required: boolean,
): TrackCameraOp =>
  ({ op: "tcam.target.required", track_id: trackId, required });
export const opTcamTargetAnchor = (
  trackId: string, u: number, v: number,
): TrackCameraOp =>
  ({ op: "tcam.target.anchor", track_id: trackId, u, v });
export const opTcamTargetRepin = (trackId: string): TrackCameraOp =>
  ({ op: "tcam.target.repin", track_id: trackId });
export const opTcamPreset = (preset: string): TrackCameraOp =>
  ({ op: "tcam.preset", preset });
export const opTcamAnchor = (u: number, v: number): TrackCameraOp =>
  ({ op: "tcam.anchor", u, v });
export const opTcamOffset = (f: {
  u?: number; v?: number; x?: number; y?: number;
}): TrackCameraOp => ({
  op: "tcam.offset",
  ...(f.u !== undefined ? { u: f.u } : {}),
  ...(f.v !== undefined ? { v: f.v } : {}),
  ...(f.x !== undefined ? { x: f.x } : {}),
  ...(f.y !== undefined ? { y: f.y } : {}) });
export const opTcamHeadroom = (f: {
  mode?: string; fraction?: number;
}): TrackCameraOp => ({
  op: "tcam.headroom",
  ...(f.mode !== undefined ? { mode: f.mode } : {}),
  ...(f.fraction !== undefined ? { fraction: f.fraction } : {}) });
export const opTcamLeadroom = (f: {
  mode?: string; fraction?: number; direction?: [number, number] | null;
}): TrackCameraOp => ({
  op: "tcam.leadroom",
  ...(f.mode !== undefined ? { mode: f.mode } : {}),
  ...(f.fraction !== undefined ? { fraction: f.fraction } : {}),
  ...(f.direction !== undefined ? { direction: f.direction } : {}) });
export const opTcamSafeMargins = (x: number, y: number): TrackCameraOp =>
  ({ op: "tcam.safe_margins", x, y });
export const opTcamStrength = (strength: number): TrackCameraOp =>
  ({ op: "tcam.strength", strength });
export const opTcamSmooth = (tauSeconds: number): TrackCameraOp =>
  ({ op: "tcam.smooth", tau_seconds: tauSeconds });
export const opTcamDeadzone = (w: number, h: number): TrackCameraOp =>
  ({ op: "tcam.deadzone", w, h });
export const opTcamDamping = (damping: number): TrackCameraOp =>
  ({ op: "tcam.damping", damping });
export const opTcamMotion = (f: {
  maxSpeed?: number | null; maxAccel?: number | null;
}): TrackCameraOp => ({
  op: "tcam.motion",
  ...(f.maxSpeed !== undefined ? { max_speed: f.maxSpeed } : {}),
  ...(f.maxAccel !== undefined ? { max_accel: f.maxAccel } : {}) });
export const opTcamAxes = (axes: "both" | "x" | "y"): TrackCameraOp =>
  ({ op: "tcam.axes", axes });
export const opTcamZoom = (f: {
  enabled?: boolean; occupancy?: number; padding?: number;
  minZoom?: number | null; maxZoom?: number | null;
  tauSeconds?: number; deadZone?: number;
  maxRate?: number | null; maxAccel?: number | null;
}): TrackCameraOp => ({
  op: "tcam.zoom",
  ...(f.enabled !== undefined ? { enabled: f.enabled } : {}),
  ...(f.occupancy !== undefined ? { occupancy: f.occupancy } : {}),
  ...(f.padding !== undefined ? { padding: f.padding } : {}),
  ...(f.minZoom !== undefined ? { min_zoom: f.minZoom } : {}),
  ...(f.maxZoom !== undefined ? { max_zoom: f.maxZoom } : {}),
  ...(f.tauSeconds !== undefined
    ? { tau_seconds: f.tauSeconds } : {}),
  ...(f.deadZone !== undefined ? { dead_zone: f.deadZone } : {}),
  ...(f.maxRate !== undefined ? { max_rate: f.maxRate } : {}),
  ...(f.maxAccel !== undefined ? { max_accel: f.maxAccel } : {}) });
export const opTcamConfidence = (min: number): TrackCameraOp =>
  ({ op: "tcam.confidence", min });
export const opTcamLoss = (f: {
  policy?: "hold_last" | "authored" | "refuse";
  holdMaxFrames?: number | null; reacquireFrames?: number;
  minValidTargets?: number;
}): TrackCameraOp => ({
  op: "tcam.loss",
  ...(f.policy !== undefined ? { policy: f.policy } : {}),
  ...(f.holdMaxFrames !== undefined
    ? { hold_max_frames: f.holdMaxFrames } : {}),
  ...(f.reacquireFrames !== undefined
    ? { reacquire_frames: f.reacquireFrames } : {}),
  ...(f.minValidTargets !== undefined
    ? { min_valid_targets: f.minValidTargets } : {}) });
export const opTcamRevisionPolicy = (
  policy: "report" | "strict",
): TrackCameraOp => ({ op: "tcam.revision_policy", policy });
export const opTcamWindow = (f: {
  fromFrame?: number | null; toFrame?: number | null;
}): TrackCameraOp => ({
  op: "tcam.window",
  ...(f.fromFrame !== undefined ? { from_frame: f.fromFrame } : {}),
  ...(f.toFrame !== undefined ? { to_frame: f.toFrame } : {}) });
export const opTcamOverride = (f: {
  enabled?: boolean; dx?: number; dy?: number; zoomScale?: number;
  contributionEnabled?: boolean;
}): TrackCameraOp => ({
  op: "tcam.override",
  ...(f.enabled !== undefined ? { enabled: f.enabled } : {}),
  ...(f.dx !== undefined ? { dx: f.dx } : {}),
  ...(f.dy !== undefined ? { dy: f.dy } : {}),
  ...(f.zoomScale !== undefined ? { zoom_scale: f.zoomScale } : {}),
  ...(f.contributionEnabled !== undefined
    ? { contribution_enabled: f.contributionEnabled } : {}) });
export const opTcamReset = (keepTargets?: boolean): TrackCameraOp => ({
  op: "tcam.reset",
  ...(keepTargets !== undefined ? { keep_targets: keepTargets } : {}) });
