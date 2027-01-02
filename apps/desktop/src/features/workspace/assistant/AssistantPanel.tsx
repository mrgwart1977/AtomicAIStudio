import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import clsx from "clsx";
import { apiFetch } from "../../../api/client";
import type {
  AnimPreset, CommandProposal, MaskRow, TimelineClip,
  TimelineDetail, TrackingTrackRow,
} from "../../../api/types";
import {
  useApp, EMPTY_ASSISTANT_SESSION, type AssistantSession,
  type PendingEditProposal,
} from "../../../stores/appStore";
import { clipTlExtent } from "../timelineMath";
import { canonicalJson } from "../anim/animEval";
import {
  commitOps, describeEffect, isStaleError, previewOps, proposalStale,
  type AnimOp,
} from "../anim/animBridge";
import { parseIntent } from "./intent";
import {
  planRecipe, RECIPES, type Overrides, type RecipeId,
} from "./recipes";
import {
  GRAPH_TRIGGER, graphContext, graphValueAction, parseGraphIntent,
  planGraphActions, transformGraphAction, type GraphCtx,
} from "./graphAssist";
import { animClipboard } from "../anim/animOps";
import { fetchPresets } from "../anim/presetBridge";
import {
  parsePresetIntent, planPresetApply, PRESET_TRIGGER,
  recommendPresets,
} from "./presetAssist";
import {
  parseSpatialIntent, planSpatial, SPATIAL_TRIGGER,
} from "./spatialAssist";
import {
  bindPayload, commitSpatial, previewSpatial, updatePayload,
} from "../anim/spatialBridge";
import {
  CAMERA_TRIGGER, parseCameraIntent, planCamera,
} from "./cameraAssist";
import {
  assignCameraPayload, cameraOpsPayload, commitCamera,
  createCameraPayload, previewCamera,
} from "../anim/cameraBridge";
import {
  FOLLOW_TRIGGER, parseFollowIntent, planFollow,
} from "./followAssist";
import {
  commitFollow, createFollowPayload, followOpsPayload,
  previewFollow,
} from "../anim/followBridge";
import {
  parsePreviewIntent, planPreview, PREVIEW_TRIGGER,
  PREVIEW_MAX_SEGMENT_FRAMES,
} from "./previewAssist";
import {
  TRACK_TRIGGER, TRACK_LANE_GUARD, parseTrackIntent, planTrack,
  DEFAULT_TRACK_METHOD,
} from "./trackAssist";
import {
  commitTrack, createTrackPayload, deleteTrackPayload,
  previewTrack, trackOpsPayload, trackRetrackPayload,
  trackRunPayload,
} from "../anim/trackBridge";
import {
  MASK_TRIGGER, MASK_GUARD, parseMaskIntent, planMask,
} from "./maskAssist";
import {
  commitMask, createMaskPayload, deleteMaskPayload,
  duplicateMaskPayload, maskOpsPayload, maskReorderPayload,
  previewMask, type MaskShape,
} from "../anim/maskBridge";
import {
  TRACKCAM_TRIGGER, parseTrackCamIntent, planTrackCamera,
} from "./trackCameraAssist";
import {
  bindingOpsPayload, commitBinding, createBindingPayload,
  previewBinding,
} from "../anim/trackCameraBridge";
import {
  TRACKING_WS_TRIGGER, parseTrackingWsIntent, planTrackingWs,
} from "./trackingWsAssist";
import {
  COMPOSITE_TRIGGER, COMPOSITE_MASK_GUARD,
  parseCompositeIntent, planComposite,
} from "./compositeAssist";
import { srcFrameToTl } from "../tracking/trackingMath";
import { explainInterval } from "../preview/hybridSelect";
import { commitCommand, previewCommand } from "../../../api/commands";
import { visualProgramEnd } from "../preview/frameMap";
import {
  listAssetVersions, listCameras, listCameraFollows, listClipMasks,
  listTrackingCameras, listTracks,
} from "../../../api/client";

/** AVEP-1-I5 — persistent contextual creative assistant.
 *
 * A local, rule-based helper: deterministic recipe recommendations +
 * a bounded supported-intent interpreter. It reads the SHARED editing
 * context (timeline/clip/playhead/selection/pending proposal), plans
 * staged ops, previews them through the nine-command bridge and only
 * commits on explicit approval. Recommendation/override context lives
 * in a per-timeline session — preserved across workspace switches,
 * isolated between timelines, cleared on project switch. No external
 * model, no natural-language reasoning claims, no background agency. */

const WORKSPACE_LABEL: Record<string, string> = {
  guided_edit: "Guided Edit", timeline: "Professional",
  animation: "Animation", tracking: "Tracking",
  assistant: "the Assistant",
};

export function AssistantPanel() {
  const project = useApp((s) => s.currentProject());
  const refreshProject = useApp((s) => s.refreshProjectData);
  const open = useApp((s) => s.assistantOpen);
  const setOpen = useApp((s) => s.setAssistantOpen);
  const tlId = useApp((s) => s.editTimelineId);
  const clipId = useApp((s) => s.editClipId);
  const clipIds = useApp((s) => s.editClipIds);
  const trackId = useApp((s) => s.editTrackId);
  const frame = useApp((s) => s.editFrame);
  const tab = useApp((s) => s.workspaceTab);
  const pendingShared = useApp((s) => s.pendingEdit);
  const graphSel = useApp((s) => s.editGraphSel);
  const sessions = useApp((s) => s.assistantSessions);
  const setSession = useApp((s) => s.setAssistantSession);

  const session: AssistantSession = (tlId && sessions[tlId])
    ? sessions[tlId] : EMPTY_ASSISTANT_SESSION;
  const patchSession = useCallback((p: Partial<AssistantSession>) => {
    if (!tlId) return;
    setSession(tlId, { ...session, ...p });
  }, [tlId, session, setSession]);

  const [detail, setDetail] = useState<TimelineDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [parsed, setParsed] = useState<ReturnType<typeof parseIntent> | null>(null);
  /** AVEP-2-I4 — the preset library this project's recommendations
   * and preset-addressed prompts resolve against. Refetched when the
   * project or panel opens; builtin/user scopes both surface. */
  const [presetLib, setPresetLib] = useState<AnimPreset[]>([]);
  /** AVEP-3-I2 — the current spatial-plan step's preview, staged
   * between the step's Preview and its explicit Apply. */
  const [spatialStepProposal, setSpatialStepProposal] =
    useState<CommandProposal | null>(null);
  /** AVEP-3-I3 — the current camera-plan step's preview + the project
   * camera library the planner resolves named targets against. */
  const [cameraStepProposal, setCameraStepProposal] =
    useState<CommandProposal | null>(null);
  const [cameraLib, setCameraLib] = useState<
    { id: string; name: string }[]>([]);
  /** AVEP-3-I4 — the current follow-plan step's preview + the follow
   * library (which cameras already own a follow row — 1:1 decides
   * create-vs-reconfigure). */
  const [followStepProposal, setFollowStepProposal] =
    useState<CommandProposal | null>(null);
  const [followLib, setFollowLib] = useState<
    { id: string; camera_id: string }[]>([]);
  /** AVEP-P4 — the staged preview request's command preview, held
   * between its Preview and its explicit Apply (a render commits to a
   * job; a clear commits synchronously). */
  const [previewStepProposal, setPreviewStepProposal] =
    useState<CommandProposal | null>(null);
  /** AVEP-4-I1 — the current tracking-plan step's preview + the
   * project tracking library (the planner resolves an existing
   * clip-bound track vs 'a new track'). */
  const [trackStepProposal, setTrackStepProposal] =
    useState<CommandProposal | null>(null);
  const [trackLib, setTrackLib] = useState<TrackingTrackRow[]>([]);
  /** AVEP-4-I2 — the current masking-plan step's preview + the
   * clip's mask stack (the planner resolves the selected/existing
   * target vs a create). */
  const [maskStepProposal, setMaskStepProposal] =
    useState<CommandProposal | null>(null);
  const [maskLib, setMaskLib] = useState<MaskRow[]>([]);
  const editMaskId = useApp((s) => s.editMaskId);
  /** AVEP-4-I3 — the current tracking-camera plan step's preview +
   * the binding library (which cameras already own a binding row —
   * 1:1 decides create-vs-reconfigure). */
  const [trackCamStepProposal, setTrackCamStepProposal] =
    useState<CommandProposal | null>(null);
  const [trackCamLib, setTrackCamLib] = useState<
    { id: string; camera_id: string }[]>([]);
  /** AVEP-4-I4 — the current tracking-workspace plan step's preview
   * (governed steps only — presentation steps apply directly). */
  const [trackWsStepProposal, setTrackWsStepProposal] =
    useState<CommandProposal | null>(null);
  /** AVEP-4-I5 — the current compositing plan step's preview
   * (governed steps only — presentation steps apply directly). */
  const [compositeStepProposal, setCompositeStepProposal] =
    useState<CommandProposal | null>(null);

  const pid = project?.id;
  const seq = useRef(0);
  const refreshDetail = useCallback(async () => {
    if (!pid || !tlId) { setDetail(null); return; }
    const p = pid, t = tlId;
    const s = ++seq.current;
    const d = await apiFetch<TimelineDetail>(
      `/api/projects/${p}/timelines/${t}`);
    if (s !== seq.current ||
        useApp.getState().currentProjectId !== p ||
        useApp.getState().editTimelineId !== t) return;
    setDetail(d);
  }, [pid, tlId]);
  useEffect(() => {
    refreshDetail().catch(
      (e) => setError(e instanceof Error ? e.message : String(e)));
  }, [refreshDetail]);

  useEffect(() => {
    if (!pid || !open) { setPresetLib([]); return; }
    let live = true;
    fetchPresets(pid, { limit: 100 })
      .then((l) => { if (live) setPresetLib(l.items); })
      .catch(() => { if (live) setPresetLib([]); });
    return () => { live = false; };
  }, [pid, open]);

  /* AVEP-3-I3 — the camera library resolves named targets
   * ('on camera NAME') and disclose replace targets for
   * assignment planning. */
  useEffect(() => {
    if (!pid || !open) { setCameraLib([]); return; }
    let live = true;
    listCameras(pid)
      .then((l) => { if (live) setCameraLib(l); })
      .catch(() => { if (live) setCameraLib([]); });
    return () => { live = false; };
  }, [pid, open]);

  /* AVEP-3-I4 — the follow library decides create-vs-reconfigure
   * (one follow per camera). */
  useEffect(() => {
    if (!pid || !open) { setFollowLib([]); return; }
    let live = true;
    listCameraFollows(pid)
      .then((l) => { if (live) setFollowLib(l); })
      .catch(() => { if (live) setFollowLib([]); });
    return () => { live = false; };
  }, [pid, open]);

  /* AVEP-4-I1 — the tracking library decides existing-target-vs-
   * create and supplies the pinned revision every step commits
   * against. */
  useEffect(() => {
    if (!pid || !open) { setTrackLib([]); return; }
    let live = true;
    listTracks(pid)
      .then((l) => { if (live) setTrackLib(l); })
      .catch(() => { if (live) setTrackLib([]); });
    return () => { live = false; };
  }, [pid, open]);

  const clip: TimelineClip | null = detail?.clips.find(
    (c) => c.id === clipId) ?? null;
  const extent = clip ? clipTlExtent(clip, detail!) : 0;
  const fps = detail ? detail.fps_num / detail.fps_den : 0;
  const clipLocal = clip ? frame - clip.start_frames : 0;

  /* AVEP-4-I1 — the clip's pinned source geometry (probe dims +
   * frame count) the tracking planner pins anchors/intervals
   * against. Loaded with the clip selection; null while unresolved —
   * tracking prompts then issue rather than guessing. */
  const [clipProbe, setClipProbe] = useState<{
    assetId: string; w: number; h: number; frames: number;
  } | null>(null);
  const clipAssetKey = clip
    ? `${clip.source_asset_id}:${clip.source_version_id}` : null;
  useEffect(() => {
    if (!pid || !open || !clip || !clipAssetKey) {
      setClipProbe(null); return;
    }
    let live = true;
    listAssetVersions(pid, clip.source_asset_id)
      .then((vs) => {
        if (!live) return;
        const v = vs.find((x) => x.id === clip.source_version_id)
          ?? vs[vs.length - 1];
        const p = v?.media_json?.probe;
        setClipProbe(p?.width && p?.height
          ? { assetId: clip.source_asset_id,
              w: Number(p.width), h: Number(p.height),
              frames: Number(p.frames ?? clip.src_frames ?? 0) }
          : null);
      })
      .catch(() => { if (live) setClipProbe(null); });
    return () => { live = false; };
  }, [pid, open, clipAssetKey]);

  /* AVEP-4-I2 — the clip's mask stack decides selected-vs-existing-
   * target and supplies each step's pinned expected_mask_revision. */
  useEffect(() => {
    if (!pid || !open || !clip) { setMaskLib([]); return; }
    const cid = clip.id;
    let live = true;
    listClipMasks(pid, cid)
      .then((o) => { if (live) setMaskLib(o.masks); })
      .catch(() => { if (live) setMaskLib([]); });
    return () => { live = false; };
  }, [pid, open, clip?.id]);

  /* AVEP-4-I3 — the binding library decides create-vs-reconfigure
   * (one tracking-camera binding per camera). */
  useEffect(() => {
    if (!pid || !open) { setTrackCamLib([]); return; }
    let live = true;
    listTrackingCameras(pid)
      .then((l) => { if (live) setTrackCamLib(l); })
      .catch(() => { if (live) setTrackCamLib([]); });
    return () => { live = false; };
  }, [pid, open]);

  /** I2-QM (R03) — resolve the published curve-graph selection
   * against authoritative committed state. Ops covered by the shared
   * pending proposal mark the key pending — committed values are
   * reported, never the staged projection. */
  const selForGraph = graphSel && clip && detail &&
    graphSel.timelineId === detail.id &&
    graphSel.clipId === clip.id ? graphSel : null;
  const gctx: GraphCtx | null = useMemo(() =>
    clip && detail && selForGraph
      ? graphContext(clip, detail, selForGraph,
          pendingShared && pendingShared.timelineId === tlId
            ? pendingShared.ops : [])
      : null,
  [clip, detail, selForGraph, pendingShared, tlId]);
  const gactions = useMemo(() => gctx
    ? planGraphActions(gctx,
        selForGraph!.keys.length ? selForGraph!.keys
          : [{ channelId: gctx.channel.id, keyId: gctx.key.id,
               param: gctx.sel.param }])
    : [], [gctx, selForGraph]);

  const plan = useMemo(() => {
    if (!session.recipeId || !clip || !detail) return null;
    return planRecipe(session.recipeId as RecipeId,
      { clip, detail, extent }, session.overrides as Overrides);
  }, [session.recipeId, session.overrides, clip, detail, extent]);

  /** AVEP-2-I4 — contextual preset recommendations: consume the
   * ACTUAL clip (keyed channels, extent, export posture) and rank the
   * live library with reasons; a click pins a presetRequest. */
  const presetRecs = useMemo(() =>
    clip && detail && presetLib.length
      ? recommendPresets(
          { clip, detail, extent, clipLocal }, presetLib, 4)
      : [], [clip, detail, extent, clipLocal, presetLib]);

  /** Bounded multi-clip surface — the actual selection, capped; the
   * plan explains the pinning. */
  const presetClips = useMemo(() => {
    if (!detail || !clip) return [];
    const sel = clipIds.length ? clipIds : [clip.id];
    return detail.clips.filter((c) => sel.includes(c.id)).slice(0, 8);
  }, [detail, clip, clipIds]);

  /** The shared pending envelope — the panel only acts on it when it
   * belongs to THIS timeline and (for session fingerprinting) was
   * staged by the assistant. */
  const pending: PendingEditProposal | null = pendingShared &&
    pendingShared.timelineId === tlId ? pendingShared : null;
  const stale = proposalStale(pending, detail);
  const fingerprint = pending ? canonicalJson(pending.ops) : null;
  const drifted = !!pending && pending.workspace === "assistant" &&
    session.stagedOpsJson !== null &&
    session.stagedOpsJson !== fingerprint;

  const run = async (commit: () => Promise<unknown>): Promise<boolean> => {
    setError(null); setBusy(true);
    try {
      await commit();
      await Promise.all([refreshDetail(), refreshProject()]);
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    } finally { setBusy(false); }
  };

  /** Discard an assistant-staged proposal for this timeline when the
   * request changed — approval must apply the actually-previewed ops,
   * so a changed request requires a fresh preview (I5-F). Returns the
   * user-facing note when a proposal was dropped. */
  const discardAssistantStaged = (): string | null => {
    const st = useApp.getState();
    if (st.pendingEdit && st.pendingEdit.workspace === "assistant" &&
        st.pendingEdit.timelineId === tlId) {
      st.setPendingEdit(null);
      return "request changed — the previous proposal was " +
        "discarded; preview again";
    }
    return null;
  };

  const pickRecipe = (id: string | null) => {
    const discarded = discardAssistantStaged();
    setParsed(null);
    patchSession({ recipeId: id, graphRequest: null, presetRequest: null,
      spatialRequest: null, cameraRequest: null, followRequest: null,
      previewRequest: null, trackRequest: null, maskRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
      note: discarded, ...(discarded ? { stagedOpsJson: null } : {}) });
  };

  /** AVEP-3-I2 — ordered spatial plan execution. Each step previews
   * through the governed command, shows the proposal, and commits
   * only on a second explicit click; steps run strictly in order. */
  const spatialStepPayload = () => {
    const r = session.spatialRequest;
    if (!r || !clip || !detail) return null;
    /* I2-QM (R03) — the recipe is pinned to the clip it was planned
     * for; a clip switch mid-plan never retargets a step (the card
     * discloses staleness instead of previewing). */
    if (clip.id !== r.clipId) return null;
    if (r.stepIndex === 0) {
      return { command: "spatial.path.create" as const,
        payload: { name: `assistant ${r.label.split(" (")[0]}`,
          geometry: r.geometry } };
    }
    if (r.stepIndex === 1) {
      if (!r.createdPathId) return null;
      return { command: "timeline.spatial.bind" as const,
        payload: bindPayload(detail, clip.id, r.createdPathId) };
    }
    if (r.stepIndex === 2) {
      return { command: "timeline.spatial.update" as const,
        payload: updatePayload(detail, clip.id,
          r.ops as Parameters<typeof updatePayload>[2]) };
    }
    return null;
  };

  const previewSpatialStep = () => {
    const r = session.spatialRequest;
    const step = spatialStepPayload();
    if (!project || !r || !step) return;
    setError(null); setBusy(true); setSpatialStepProposal(null);
    void previewSpatial(project.id, step.command, step.payload)
      .then(setSpatialStepProposal)
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const applySpatialStep = () => {
    const r = session.spatialRequest;
    const step = spatialStepPayload();
    if (!project || !r || !step || !spatialStepProposal) return;
    void run(() => commitSpatial(project.id, step.command, step.payload)
      .then(async () => {
        setSpatialStepProposal(null);
        let created = r.createdPathId;
        if (r.stepIndex === 0) {
          /* CommitResult carries no created-entity id — resolve the
           * new path from the library listing by its created name. */
          try {
            const { listSpatialPaths } =
              await import("../../../api/client");
            const rows = await listSpatialPaths(project.id);
            const want = String(step.payload.name ?? "");
            const mine = rows.filter((p) => p.name === want).pop();
            if (mine) created = mine.id;
          } catch { /* unresolved id surfaces on the bind step */ }
        }
        patchSession({
          spatialRequest: { ...r,
            stepIndex: r.stepIndex + 1, createdPathId: created },
          note: r.stepIndex + 1 >= r.stepLabels.length
            ? "spatial plan complete — binding commits disabled " +
              "(inert); enable it in the Spatial panel"
            : `step ${r.stepIndex + 1} committed — ` +
              `${r.stepLabels[r.stepIndex + 1]} next` });
      })).then((ok) => {
        /* I2-QM (R03) — a refused/failed step leaves earlier commits
         * in place: the partial state is disclosed explicitly (never
         * presented as all-or-nothing); the step stays pending and
         * can be retried, undone per step, or cancelled. */
        if (!ok && r.stepIndex > 0) {
          patchSession({ note:
            `step ${r.stepIndex + 1} failed — ${r.stepIndex} earlier ` +
            "step(s) already committed; the recipe is PARTIAL" +
            (r.createdPathId
              ? ` — path '${r.createdPathId}' remains in the library`
              : "") +
            "; undo per step from the workspace header or cancel " +
            "the plan" });
        }
      });
  };

  /** I2-QM (R03) — explicit plan cancellation; discloses any steps
   * already committed (no silent rollback claim). */
  const cancelSpatialPlan = () => {
    const r = session.spatialRequest;
    if (!r) return;
    setSpatialStepProposal(null);
    patchSession({ spatialRequest: null,
      note: r.stepIndex > 0
        ? `plan cancelled — ${r.stepIndex} of ` +
          `${r.stepLabels.length} steps were already committed ` +
          "(no automatic rollback)" +
          (r.createdPathId
            ? `; path '${r.createdPathId}' remains in the library`
            : "")
        : "plan cancelled — nothing was committed" });
  };

  /** AVEP-3-I3 — ordered camera plan execution: create → ops → assign
   * commit as separate governed commands, strictly in order, each
   * with its own preview → Apply. The camera id resolves after the
   * create step commits (listCameras by name). */
  const cameraStepPayload = () => {
    const r = session.cameraRequest;
    if (!r || !clip || !detail) return null;
    if (clip.id !== r.clipId) return null;
    const command = r.stepCommands[r.stepIndex];
    const camId = r.createdCameraId ?? r.targetCameraId;
    if (command === "camera.create") {
      return { command: "camera.create" as const,
        payload: createCameraPayload({ name: r.newCameraName! }) };
    }
    if (command === "camera.ops") {
      if (!camId) return null;
      return { command: "camera.ops" as const,
        payload: cameraOpsPayload({ cameraId: camId,
          ops: r.ops as Parameters<typeof cameraOpsPayload>[0]["ops"] }) };
    }
    if (command === "timeline.camera.assign") {
      if (!camId) return null;
      return { command: "timeline.camera.assign" as const,
        payload: assignCameraPayload({ detail,
          shotId: r.assign === "shot" ? r.shotId : null,
          cameraId: camId }) };
    }
    return null;
  };

  const previewCameraStep = () => {
    const r = session.cameraRequest;
    const step = cameraStepPayload();
    if (!project || !r || !step) return;
    setError(null); setBusy(true); setCameraStepProposal(null);
    void previewCamera(project.id, step.command, step.payload)
      .then(setCameraStepProposal)
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const applyCameraStep = () => {
    const r = session.cameraRequest;
    const step = cameraStepPayload();
    if (!project || !r || !step || !cameraStepProposal) return;
    void run(() => commitCamera(project.id, step.command, step.payload)
      .then(async () => {
        setCameraStepProposal(null);
        let created = r.createdCameraId;
        if (step.command === "camera.create") {
          /* CommitResult carries no created-entity id — resolve the
           * new camera from the library listing by its name. */
          try {
            const rows = await listCameras(project.id);
            const mine = rows.filter(
              (c) => c.name === r.newCameraName).pop();
            if (mine) {
              created = mine.id;
              setCameraLib(rows);
            }
          } catch { /* unresolved id surfaces on the next step */ }
        }
        patchSession({
          cameraRequest: { ...r,
            stepIndex: r.stepIndex + 1, createdCameraId: created },
          note: r.stepIndex + 1 >= r.stepLabels.length
            ? "camera plan complete — the camera commits DISABLED " +
              "(inert); enable it in the Camera panel when the " +
              "framing is right"
            : `step ${r.stepIndex + 1} committed — ` +
              `${r.stepLabels[r.stepIndex + 1]} next` });
      })).then((ok) => {
        if (!ok && r.stepIndex > 0) {
          patchSession({ note:
            `step ${r.stepIndex + 1} failed — ${r.stepIndex} earlier ` +
            "step(s) already committed; the plan is PARTIAL" +
            (r.createdCameraId
              ? ` — camera '${r.createdCameraId}' remains in the ` +
                "library"
              : "") +
            "; undo per step from the workspace header or cancel " +
            "the plan" });
        }
      });
  };

  const cancelCameraPlan = () => {
    const r = session.cameraRequest;
    if (!r) return;
    setCameraStepProposal(null);
    patchSession({ cameraRequest: null,
      note: r.stepIndex > 0
        ? `camera plan cancelled — ${r.stepIndex} of ` +
          `${r.stepLabels.length} steps were already committed ` +
          "(no automatic rollback)" +
          (r.createdCameraId
            ? `; camera '${r.createdCameraId}' remains in the library`
            : "")
        : "camera plan cancelled — nothing was committed" });
  };

  /** AVEP-3-I4 — ordered follow plan execution: create → ops commit
   * as separate governed commands, strictly in order, each with its
   * own preview → Apply. The follow id resolves after the create
   * step commits (listCameraFollows by camera_id — 1:1 per camera). */
  const followStepPayload = () => {
    const r = session.followRequest;
    if (!r || !clip || !detail) return null;
    if (clip.id !== r.clipId) return null;
    const command = r.stepCommands[r.stepIndex];
    const folId = r.createdFollowId
      ?? followLib.find((f) => f.camera_id === r.targetCameraId)?.id
      ?? null;
    if (command === "camerafollow.create") {
      return { command: "camerafollow.create" as const,
        payload: createFollowPayload({
          cameraId: r.targetCameraId }) };
    }
    if (command === "camerafollow.ops") {
      if (!folId) return null;
      return { command: "camerafollow.ops" as const,
        payload: followOpsPayload({ followId: folId,
          ops: r.ops as Parameters<typeof followOpsPayload>[0]["ops"] }) };
    }
    return null;
  };

  const previewFollowStep = () => {
    const r = session.followRequest;
    const step = followStepPayload();
    if (!project || !r || !step) return;
    setError(null); setBusy(true); setFollowStepProposal(null);
    void previewFollow(project.id, step.command, step.payload)
      .then(setFollowStepProposal)
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const applyFollowStep = () => {
    const r = session.followRequest;
    const step = followStepPayload();
    if (!project || !r || !step || !followStepProposal) return;
    void run(() => commitFollow(project.id, step.command, step.payload)
      .then(async () => {
        setFollowStepProposal(null);
        let created = r.createdFollowId;
        if (step.command === "camerafollow.create") {
          /* CommitResult carries no created-entity id — resolve the
           * new follow from the library listing by camera_id (the
           * 1:1 binding makes it unique). */
          try {
            const rows = await listCameraFollows(project.id);
            const mine = rows.find(
              (f) => f.camera_id === r.targetCameraId);
            if (mine) {
              created = mine.id;
              setFollowLib(rows);
            }
          } catch { /* unresolved id surfaces on the next step */ }
        }
        patchSession({
          followRequest: { ...r,
            stepIndex: r.stepIndex + 1, createdFollowId: created },
          note: r.stepIndex + 1 >= r.stepLabels.length
            ? "follow plan complete — the follow commits DISABLED " +
              "(inert) unless the plan carried 'enable it'"
            : `step ${r.stepIndex + 1} committed — ` +
              `${r.stepLabels[r.stepIndex + 1]} next` });
      })).then((ok) => {
        if (!ok && r.stepIndex > 0) {
          patchSession({ note:
            `step ${r.stepIndex + 1} failed — ${r.stepIndex} earlier ` +
            "step(s) already committed; the plan is PARTIAL" +
            (r.createdFollowId
              ? ` — follow '${r.createdFollowId}' remains in the ` +
                "library"
              : "") +
            "; undo per step from the workspace header or cancel " +
            "the plan" });
        }
      });
  };

  const cancelFollowPlan = () => {
    const r = session.followRequest;
    if (!r) return;
    setFollowStepProposal(null);
    patchSession({ followRequest: null,
      note: r.stepIndex > 0
        ? `follow plan cancelled — ${r.stepIndex} of ` +
          `${r.stepLabels.length} steps were already committed ` +
          "(no automatic rollback)" +
          (r.createdFollowId
            ? `; follow '${r.createdFollowId}' remains in the library`
            : "")
        : "follow plan cancelled — nothing was committed" });
  };

  /** AVEP-4-I3 — ordered tracking-camera plan execution: create →
   * ops commit as separate governed commands, strictly in order,
   * each with its own preview → Apply. The binding id resolves after
   * the create step commits (listTrackCameraBindings by camera_id —
   * 1:1 per camera). */
  const trackCamStepPayload = () => {
    const r = session.trackCamRequest;
    if (!r || !clip || !detail) return null;
    if (clip.id !== r.clipId) return null;
    const command = r.stepCommands[r.stepIndex];
    const bindId = r.createdBindingId
      ?? trackCamLib.find((b) => b.camera_id === r.targetCameraId)?.id
      ?? null;
    if (command === "trackcamera.create") {
      return { command: "trackcamera.create" as const,
        payload: createBindingPayload({
          cameraId: r.targetCameraId,
          timelineId: r.timelineId }) };
    }
    if (command === "trackcamera.ops") {
      if (!bindId) return null;
      return { command: "trackcamera.ops" as const,
        payload: bindingOpsPayload({ bindingId: bindId,
          ops: r.ops as Parameters<typeof bindingOpsPayload>[0]["ops"] }) };
    }
    return null;
  };

  const previewTrackCamStep = () => {
    const r = session.trackCamRequest;
    const step = trackCamStepPayload();
    if (!project || !r || !step) return;
    setError(null); setBusy(true); setTrackCamStepProposal(null);
    void previewBinding(project.id, step.command, step.payload)
      .then(setTrackCamStepProposal)
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const applyTrackCamStep = () => {
    const r = session.trackCamRequest;
    const step = trackCamStepPayload();
    if (!project || !r || !step || !trackCamStepProposal) return;
    void run(() => commitBinding(project.id, step.command, step.payload)
      .then(async () => {
        setTrackCamStepProposal(null);
        let created = r.createdBindingId;
        if (step.command === "trackcamera.create") {
          /* CommitResult carries no created-entity id — resolve the
           * new binding from the library listing by camera_id (the
           * 1:1 binding makes it unique). */
          try {
            const rows = await listTrackingCameras(project.id);
            const mine = rows.find(
              (b) => b.camera_id === r.targetCameraId);
            if (mine) {
              created = mine.id;
              setTrackCamLib(rows);
            }
          } catch { /* unresolved id surfaces on the next step */ }
        }
        patchSession({
          trackCamRequest: { ...r,
            stepIndex: r.stepIndex + 1, createdBindingId: created },
          note: r.stepIndex + 1 >= r.stepLabels.length
            ? "tracking-camera plan complete — the binding commits " +
              "DISABLED (inert) unless the plan carried 'enable it'"
            : `step ${r.stepIndex + 1} committed — ` +
              `${r.stepLabels[r.stepIndex + 1]} next` });
      })).then((ok) => {
        if (!ok && r.stepIndex > 0) {
          patchSession({ note:
            `step ${r.stepIndex + 1} failed — ${r.stepIndex} earlier ` +
            "step(s) already committed; the plan is PARTIAL" +
            (r.createdBindingId
              ? ` — binding '${r.createdBindingId}' remains in the ` +
                "library"
              : "") +
            "; undo per step from the workspace header or cancel " +
            "the plan" });
        }
      });
  };

  const cancelTrackCamPlan = () => {
    const r = session.trackCamRequest;
    if (!r) return;
    setTrackCamStepProposal(null);
    patchSession({ trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
      note: r.stepIndex > 0
        ? `tracking-camera plan cancelled — ${r.stepIndex} of ` +
          `${r.stepLabels.length} steps were already committed ` +
          "(no automatic rollback)" +
          (r.createdBindingId
            ? `; binding '${r.createdBindingId}' remains in the ` +
              "library"
            : "")
        : "tracking-camera plan cancelled — nothing was committed" });
  };

  /** AVEP-4-I4 — ordered tracking-workspace plan execution. Governed
   * steps preview → commit like every domain plan; presentation
   * steps (command === null) apply directly as disclosed workspace
   * actions — navigate (shared playhead via the exact src→tl map),
   * review filter (presentation-only store field), or explain (note)
   * — never a mutation, never a silent retarget. */
  const trackWsStepPayload = () => {
    const r = session.trackingWsRequest;
    if (!r || !clip || !detail) return null;
    if (clip.id !== r.clipId) return null;
    const step = r.steps[r.stepIndex];
    if (!step || step.command === null) return null;
    if (step.command === "track.ops") {
      const tid = r.targetTrackId;
      const row = tid ? trackLib.find((t) => t.id === tid) : null;
      if (!tid || !row) return null;
      return { command: "track.ops" as const,
        payload: trackOpsPayload({ trackId: tid,
          ops: (step.ops ?? []) as Parameters<
            typeof trackOpsPayload>[0]["ops"],
          expectedTrackRevision: row.revision }) };
    }
    if (step.payload) {
      const payload = { ...step.payload };
      if ("track_id" in payload || payload.track_id !== undefined) {
        payload.track_id = r.targetTrackId ?? payload.track_id;
      }
      if ("mask_id" in payload && !payload.mask_id) {
        payload.mask_id = r.createdMaskId;
      }
      if ("binding_id" in payload && !payload.binding_id) {
        payload.binding_id = r.createdBindingId;
      }
      return { command: step.command, payload };
    }
    return null;
  };

  const previewTrackWsStep = () => {
    const r = session.trackingWsRequest;
    const step = trackWsStepPayload();
    if (!project || !r || !step) return;
    setError(null); setBusy(true); setTrackWsStepProposal(null);
    const cmd = step.command;
    const pv = cmd.startsWith("mask.")
      ? previewMask(project.id, cmd as
          "mask.create" | "mask.ops", step.payload)
      : cmd.startsWith("trackcamera.")
        ? previewBinding(project.id, cmd as
            "trackcamera.create" | "trackcamera.ops", step.payload)
        : previewTrack(project.id, cmd as
            Parameters<typeof previewTrack>[1], step.payload);
    void pv.then(setTrackWsStepProposal)
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  /** Execute a presentation step (nav / filter / explain) directly —
   * these are disclosed workspace actions, not governed commands. */
  const execTrackWsPresentation = () => {
    const r = session.trackingWsRequest;
    if (!r || !clip || !detail) return;
    const step = r.steps[r.stepIndex];
    if (!step || step.command !== null) return;
    const st = useApp.getState();
    if (step.navSrcFrame !== undefined) {
      const n = srcFrameToTl(clip, detail, step.navSrcFrame);
      if (n !== null) st.setEditFrame(n);
      patchSession({ trackingWsRequest: { ...r,
        stepIndex: r.stepIndex + 1 },
        note: n !== null
          ? `playhead → timeline frame ${n} ` +
            `(source frame ${step.navSrcFrame})`
          : `source frame ${step.navSrcFrame} is outside the ` +
            "focused clip's pinned extent — nothing navigated" +
            (step.explain?.length ? "; " + step.explain[0] : "") });
      return;
    }
    if (step.filter) {
      const f = step.filter as {
        state?: string | null; enabledOnly?: boolean;
        belowConfidence?: number | null };
      st.setTrackingWsFilter({
        state: f.state ?? null,
        enabledOnly: f.enabledOnly ?? false,
        belowConfidence: f.belowConfidence ?? null });
      patchSession({ trackingWsRequest: { ...r,
        stepIndex: r.stepIndex + 1 },
        note: f.state
          ? `review filter: showing ${f.state} observations only`
          : f.belowConfidence != null
            ? `review filter: observations below ` +
              `${f.belowConfidence} confidence highlighted`
            : "review filter cleared" });
      return;
    }
    patchSession({ trackingWsRequest: { ...r,
      stepIndex: r.stepIndex + 1 },
      note: step.explain?.join(" ") ?? "done" });
  };

  const applyTrackWsStep = () => {
    const r = session.trackingWsRequest;
    const step = trackWsStepPayload();
    if (!project || !r || !step || !trackWsStepProposal) return;
    const cmd = step.command;
    void run(async () => {
      if (cmd.startsWith("mask.")) {
        return commitMask(project.id, cmd as
          "mask.create" | "mask.ops", step.payload);
      }
      if (cmd.startsWith("trackcamera.")) {
        return commitBinding(project.id, cmd as
          "trackcamera.create" | "trackcamera.ops", step.payload);
      }
      return commitTrack(project.id, cmd as
        Parameters<typeof commitTrack>[1], step.payload);
    }).then((ok) => {
      if (ok) {
        setTrackWsStepProposal(null);
        patchSession({ trackingWsRequest: { ...r,
          stepIndex: r.stepIndex + 1 },
          note: r.stepIndex + 1 >= r.steps.length
            ? "tracking-workspace plan complete"
            : `step ${r.stepIndex + 1} committed — ` +
              `${r.steps[r.stepIndex + 1].label} next` });
      }
    });
  };

  const cancelTrackWsPlan = () => {
    const r = session.trackingWsRequest;
    if (!r) return;
    setTrackWsStepProposal(null);
    patchSession({ trackingWsRequest: null, compositeRequest: null,
      note: r.stepIndex > 0
        ? `tracking-workspace plan cancelled — ${r.stepIndex} of ` +
          `${r.steps.length} steps were already applied ` +
          "(no automatic rollback)"
        : "plan cancelled — nothing was committed" });
  };

  /** AVEP-4-I5 — ordered compositing plan execution: the governed
   * steps (timeline.composite.* / timeline.anim.batch /
   * timeline.clip.move) preview → commit in order; presentation
   * steps (navigate / explain) apply directly as disclosed workspace
   * actions. Payloads carry the interpret-time timeline pin — drift
   * refuses at commit, never a silent retarget. */
  const compositeStepPayload = () => {
    const r = session.compositeRequest;
    if (!r || !clip || !detail) return null;
    if (clip.id !== r.clipId) return null;
    const step = r.steps[r.stepIndex];
    if (!step || step.command === null) return null;
    if (step.command === "timeline.composite.ops") {
      return { command: step.command,
        payload: { timeline_id: r.timelineId, clip_id: r.clipId,
          operations: step.ops ?? [],
          expected_timeline: { id: r.timelineId,
            revision: detail.revision } } };
    }
    if (step.payload) {
      return { command: step.command, payload: { ...step.payload } };
    }
    return null;
  };

  const previewCompositeStep = () => {
    const r = session.compositeRequest;
    const step = compositeStepPayload();
    if (!project || !r || !step) return;
    setError(null); setBusy(true); setCompositeStepProposal(null);
    void previewCommand(project.id, step.command, step.payload)
      .then(setCompositeStepProposal)
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  /** Execute a presentation step (navigate / explain) directly —
   * these are disclosed workspace actions, not governed commands. */
  const execCompositePresentation = () => {
    const r = session.compositeRequest;
    if (!r) return;
    const step = r.steps[r.stepIndex];
    if (!step || step.command !== null) return;
    const st = useApp.getState();
    if (step.navTab) {
      st.setWorkspaceTab(step.navTab as Parameters<
        typeof st.setWorkspaceTab>[0]);
    }
    patchSession({ compositeRequest: { ...r,
      stepIndex: r.stepIndex + 1 },
      note: step.explain?.join(" ")
        ?? (step.navTab ? `opened ${step.navTab}` : "done") });
  };

  const applyCompositeStep = () => {
    const r = session.compositeRequest;
    const step = compositeStepPayload();
    if (!project || !r || !step || !compositeStepProposal) return;
    void run(() => commitCommand(project.id,
      project.revision, step.command, step.payload, "timeline"))
      .then((ok) => {
        if (ok) {
          setCompositeStepProposal(null);
          patchSession({ compositeRequest: { ...r,
            stepIndex: r.stepIndex + 1 },
            note: r.stepIndex + 1 >= r.steps.length
              ? "compositing plan complete"
              : `step ${r.stepIndex + 1} committed — ` +
                `${r.steps[r.stepIndex + 1].label} next` });
        }
      });
  };

  const cancelCompositePlan = () => {
    const r = session.compositeRequest;
    if (!r) return;
    setCompositeStepProposal(null);
    patchSession({ compositeRequest: null,
      note: r.stepIndex > 0
        ? `compositing plan cancelled — ${r.stepIndex} of ` +
          `${r.steps.length} steps were already applied ` +
          "(no automatic rollback)"
        : "plan cancelled — nothing was committed" });
  };

  /** AVEP-4-I1 — ordered tracking plan execution: create → ops →
   * run/retrack commit as separate governed commands, strictly in
   * order, each with its own preview → Apply. The track id resolves
   * after the create step commits (the refetched library names the
   * new row); every non-create step pins expected_track_revision to
   * the row's CURRENT revision — a concurrent edit refuses the step
   * rather than overwriting it. The run step queues a job only —
   * its proposal is applied from the Tracking panel, never auto-
   * committed by the plan. */
  const trackStepPayload = () => {
    const r = session.trackRequest;
    if (!r || !clip || !detail) return null;
    if (clip.id !== r.clipId) return null;
    const command = r.stepCommands[r.stepIndex];
    if (command === "track.create") {
      if (!r.create || !r.source) return null;
      return { command: "track.create" as const,
        payload: createTrackPayload({
          kind: r.create.kind as "point" | "rect",
          sourceAssetId: r.source.assetId,
          clipId: clip.id, timelineId: detail.id,
          anchor: r.create.anchor as { frame: number } &
            Record<string, unknown>,
          method: r.create.method as Parameters<
            typeof createTrackPayload>[0]["method"],
          name: r.create.name as string | undefined }) };
    }
    const tid = r.createdTrackId ?? r.targetTrackId;
    const row = trackLib.find((t) => t.id === tid) ?? null;
    if (!tid || !row) return null;
    if (command === "track.ops") {
      return { command: "track.ops" as const,
        payload: trackOpsPayload({ trackId: tid,
          ops: r.ops as Parameters<typeof trackOpsPayload>[0]["ops"],
          expectedTrackRevision: row.revision }) };
    }
    if (command === "track.run" && r.run) {
      return { command: "track.run" as const,
        payload: trackRunPayload({ trackIds: [tid],
          fromFrame: r.run.fromFrame, toFrame: r.run.toFrame,
          direction: r.run.direction,
          expectedRevisions: { [tid]: row.revision } }) };
    }
    if (command === "track.retrack" && r.run) {
      return { command: "track.retrack" as const,
        payload: trackRetrackPayload({ trackId: tid,
          fromFrame: r.run.fromFrame, toFrame: r.run.toFrame,
          direction: r.run.direction,
          expectedTrackRevision: row.revision }) };
    }
    if (command === "track.delete") {
      return { command: "track.delete" as const,
        payload: deleteTrackPayload(tid, row.revision) };
    }
    return null;
  };

  const previewTrackStep = () => {
    const r = session.trackRequest;
    const step = trackStepPayload();
    if (!project || !r || !step) return;
    setError(null); setBusy(true); setTrackStepProposal(null);
    void previewTrack(project.id, step.command, step.payload)
      .then(setTrackStepProposal)
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const applyTrackStep = () => {
    const r = session.trackRequest;
    const step = trackStepPayload();
    if (!project || !r || !step || !trackStepProposal) return;
    void run(() => commitTrack(project.id, step.command, step.payload)
      .then(async () => {
        setTrackStepProposal(null);
        let created = r.createdTrackId;
        if (step.command === "track.create") {
          /* CommitResult carries no created-entity id — the refetched
           * library names the row that did not exist when the plan
           * was staged (bound to this clip + source). */
          try {
            const rows = await listTracks(project.id);
            setTrackLib(rows);
            const mine = rows.find(
              (t) => t.clip_id === clip!.id &&
                t.source_asset_id === clip!.source_asset_id &&
                !trackLib.some((old) => old.id === t.id));
            if (mine) created = mine.id;
          } catch { /* unresolved id surfaces on the next step */ }
        }
        patchSession({
          trackRequest: { ...r,
            stepIndex: r.stepIndex + 1, createdTrackId: created },
          note: r.stepIndex + 1 >= r.stepLabels.length
            ? "tracking plan complete — a run step queued the job; " +
              "review its proposal in the Tracking panel and 'Apply " +
              "results' to commit engine rows"
            : `step ${r.stepIndex + 1} committed — ` +
              `${r.stepLabels[r.stepIndex + 1]} next` });
      })).then((ok) => {
        if (!ok && r.stepIndex > 0) {
          patchSession({ note:
            `step ${r.stepIndex + 1} failed — ${r.stepIndex} earlier ` +
            "step(s) already committed; the plan is PARTIAL" +
            (r.createdTrackId
              ? ` — track '${r.createdTrackId}' remains in the ` +
                "library"
              : "") +
            "; undo per step from the workspace header or cancel " +
            "the plan" });
        }
      });
  };

  const cancelTrackPlan = () => {
    const r = session.trackRequest;
    if (!r) return;
    setTrackStepProposal(null);
    patchSession({ trackRequest: null,
      note: r.stepIndex > 0
        ? `tracking plan cancelled — ${r.stepIndex} of ` +
          `${r.stepLabels.length} steps were already committed ` +
          "(no automatic rollback)" +
          (r.createdTrackId
            ? `; track '${r.createdTrackId}' remains in the library`
            : "")
        : "tracking plan cancelled — nothing was committed" });
  };

  /** AVEP-4-I2 — ordered masking plan execution: create → ops →
   * reorder → duplicate → delete as separate governed commands,
   * strictly in order, each with its own preview → Apply. The mask
   * id resolves after the create step commits (the refetched stack
   * names the new row); every non-create step pins
   * expected_mask_revision to the row's CURRENT revision — a
   * concurrent edit refuses the step rather than overwriting it. */
  const maskStepPayload = () => {
    const r = session.maskRequest;
    if (!r || !clip || !detail) return null;
    if (clip.id !== r.clipId) return null;
    const command = r.stepCommands[r.stepIndex];
    if (command === "mask.create") {
      if (!r.create) return null;
      return { command: "mask.create" as const,
        payload: createMaskPayload({
          clipId: clip.id,
          shape: r.create.shape as MaskShape,
          name: r.create.name as string | undefined,
          enabled: r.create.enabled as boolean | undefined,
          opacity: r.create.opacity as number | undefined,
          feather: r.create.feather as number | undefined,
          expansion: r.create.expansion as number | undefined,
          inverted: r.create.inverted as boolean | undefined,
          combine: r.create.combine as "add" | "subtract" |
            "intersect" | undefined }) };
    }
    const mid = r.createdMaskId ?? r.targetMaskId;
    const row = maskLib.find((m) => m.id === mid) ?? null;
    if (!mid || !row) return null;
    if (command === "mask.ops") {
      return { command: "mask.ops" as const,
        payload: maskOpsPayload({ maskId: mid,
          ops: r.ops as Parameters<typeof maskOpsPayload>[0]["ops"],
          expectedMaskRevision: row.revision }) };
    }
    if (command === "mask.reorder" && r.reorder) {
      return { command: "mask.reorder" as const,
        payload: maskReorderPayload({ clipId: clip.id,
          maskIds: r.reorder }) };
    }
    if (command === "mask.duplicate") {
      return { command: "mask.duplicate" as const,
        payload: duplicateMaskPayload(mid) };
    }
    if (command === "mask.delete") {
      return { command: "mask.delete" as const,
        payload: deleteMaskPayload(mid, row.revision) };
    }
    return null;
  };

  const previewMaskStep = () => {
    const r = session.maskRequest;
    const step = maskStepPayload();
    if (!project || !r || !step) return;
    setError(null); setBusy(true); setMaskStepProposal(null);
    void previewMask(project.id, step.command, step.payload)
      .then(setMaskStepProposal)
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const applyMaskStep = () => {
    const r = session.maskRequest;
    const step = maskStepPayload();
    if (!project || !r || !step || !maskStepProposal) return;
    void run(() => commitMask(project.id, step.command, step.payload)
      .then(async () => {
        setMaskStepProposal(null);
        let created = r.createdMaskId;
        if (step.command === "mask.create") {
          /* CommitResult carries no created-entity id — the
           * refetched stack names the row that did not exist when
           * the plan was staged. */
          try {
            const out = await listClipMasks(project.id, clip!.id);
            setMaskLib(out.masks);
            const mine = out.masks.find(
              (m) => !maskLib.some((old) => old.id === m.id));
            if (mine) created = mine.id;
          } catch { /* unresolved id surfaces on the next step */ }
        }
        patchSession({
          maskRequest: { ...r,
            stepIndex: r.stepIndex + 1, createdMaskId: created },
          note: r.stepIndex + 1 >= r.stepLabels.length
            ? "masking plan complete — the clip's stack state is " +
              "governed; enabled members render in export"
            : `step ${r.stepIndex + 1} committed — ` +
              `${r.stepLabels[r.stepIndex + 1]} next` });
      })).then((ok) => {
        if (!ok && r.stepIndex > 0) {
          patchSession({ note:
            `step ${r.stepIndex + 1} failed — ${r.stepIndex} earlier ` +
            "step(s) already committed; the plan is PARTIAL" +
            (r.createdMaskId
              ? ` — mask '${r.createdMaskId}' remains on the stack`
              : "") +
            "; undo per step from the workspace header or cancel " +
            "the plan" });
        }
      });
  };

  const cancelMaskPlan = () => {
    const r = session.maskRequest;
    if (!r) return;
    setMaskStepProposal(null);
    patchSession({ maskRequest: null,
      note: r.stepIndex > 0
        ? `masking plan cancelled — ${r.stepIndex} of ` +
          `${r.stepLabels.length} steps were already committed ` +
          "(no automatic rollback)" +
          (r.createdMaskId
            ? `; mask '${r.createdMaskId}' remains on the stack`
            : "")
        : "masking plan cancelled — nothing was committed" });
  };

  /* AVEP-P4 — preview request execution: ONE governed command
   * (timeline.preview.render / .clear) with its own preview → Apply.
   * Timeline-scoped — the plan pins timelineId at interpret time; a
   * later timeline switch discloses staleness rather than retargeting. */
  const previewRequestPayload = () => {
    const r = session.previewRequest;
    if (!r || !r.command || !detail || detail.id !== r.timelineId) {
      return null;
    }
    const payload: Record<string, unknown> = {
      timeline_id: r.timelineId };
    if (r.command === "timeline.preview.render") {
      payload.start_frame = r.startFrame;
      payload.end_frame = r.endFrame;
      if (r.profile) payload.profile = r.profile;
    }
    return { command: r.command, payload };
  };

  /* P-5 — presentation-only application: a unified-mode plan applies
   * to the shared preview store (never a timeline mutation), plus the
   * unified quality when the intent named one. Approval is still
   * explicit — Apply is the governed surface. */
  const applyPreviewMode = () => {
    const r = session.previewRequest;
    if (!r) return;
    const st = useApp.getState();
    if (r.mode) st.setPreviewMode(r.mode);
    if (r.profile) st.setPreviewSegmentProfile(
      r.profile === "p720" ? null : r.profile);
    patchSession({ previewRequest: null,
      note: `preview selection applied — mode ${r.mode ?? "unchanged"}`
        + (r.profile ? `, quality ${r.profile}` : "")
        + " (presentation only; the timeline is untouched)" });
  };

  /* P-5 — the honest coverage explanation at the pinned playhead:
   * reads the LIVE canonical map through the preview hook — the same
   * map the transport decides from. */
  const coverageExplain = (): string[] => {
    const r = session.previewRequest;
    if (!r) return [];
    const w = window as unknown as {
      __p1Preview?: { coverage?: () =>
        import("../../../api/types").PreviewCoverageDoc | null;
        mode?: () => import("../../../api/types").HybridMode } };
    const doc = w.__p1Preview?.coverage?.() ?? null;
    if (!doc) {
      return ["the coverage map is not loaded — the Preview panel "
        + "fetches it when a player mounts"];
    }
    return [explainInterval(
      w.__p1Preview?.mode?.() ?? "auto",
      doc.intervals, r.pinnedFrame)];
  };

  const previewPreviewStep = () => {
    const step = previewRequestPayload();
    if (!project || !step) return;
    setError(null); setBusy(true); setPreviewStepProposal(null);
    void previewCommand(project.id, step.command, step.payload)
      .then(setPreviewStepProposal)
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const applyPreviewStep = () => {
    const r = session.previewRequest;
    const step = previewRequestPayload();
    if (!project || !r || !step || !previewStepProposal) return;
    const rt = previewStepProposal.resolved_timeline;
    const rev = useApp.getState().currentProject()?.revision ?? 0;
    void run(() => commitCommand(project.id, rev, step.command,
      { ...step.payload,
        expected_timeline: rt
          ? { id: rt.id, revision: rt.revision } : undefined,
        /* the EDL pin matches the backend approval check — a timeline
         * edit between preview and apply refuses the commit rather
         * than rendering a superseded composition. */
        ...(step.command === "timeline.preview.render"
          ? { expected_edl_sha: rt?.edl_sha256 } : {}) },
      "assistant"))
      .then(() => {
        setPreviewStepProposal(null);
        patchSession({ previewRequest: null,
          note: step.command === "timeline.preview.render"
            ? `render queued — the segment row reports generating → ` +
              "ready in the Preview panel; playback switches to the " +
              "rendered range as coverage lands"
            : "rendered preview cache cleared — derived media only; " +
              "the timeline and originals are untouched" });
      });
  };

  const cancelPreviewPlan = () => {
    const r = session.previewRequest;
    if (!r) return;
    setPreviewStepProposal(null);
    patchSession({ previewRequest: null,
      note: "preview request cancelled — nothing was committed" });
  };

  /** AVEP-2-I4 — stage a pinned preset apply from a recommendation or
   * a resolved prompt: same previewOpsList bridge, same session
   * fingerprint, same explicit-approval requirement. */
  const stagePresetRequest = (preset: AnimPreset,
                              ov: Parameters<typeof planPresetApply>[3]) => {
    if (!clip || !detail || !presetClips.length) return;
    const res = planPresetApply(preset, presetClips,
      { clip, detail, extent, clipLocal }, ov);
    setParsed({ recipe: null, overrides: {},
      understood: res.explain, issues: res.issues });
    if (!res.ok) return;
    const discarded = discardAssistantStaged();
    patchSession({
      presetRequest: {
        label: res.explain[0] ?? `preset ${preset.name}`,
        ops: res.ops as Record<string, unknown>[],
        presetId: preset.id, count: res.ops.length },
      graphRequest: null, cameraRequest: null, followRequest: null,
      previewRequest: null, trackRequest: null, maskRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
      note: discarded,
      ...(discarded ? { stagedOpsJson: null } : {}) });
  };

  /** Preview a resolved op list through the governed bridge — recipe
   * plans and graph-context requests share this single path. */
  const previewOpsList = (ops: AnimOp[]) => {
    if (!project || !detail || !ops.length) return;
    setError(null); setBusy(true);
    void previewOps(project.id, ops, detail)
      .then((proposal) => {
        useApp.getState().setPendingEdit({
          workspace: "assistant", ops: ops as Record<string, unknown>[],
          proposal, timelineId: detail.id,
          timelineRevision: detail.revision });
        patchSession({ stagedOpsJson: canonicalJson(ops), note: null });
      })
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const previewPlan = () => {
    if (!plan || !plan.ok || !plan.ops.length) return;
    previewOpsList(plan.ops as AnimOp[]);
  };

  const applyPending = () => {
    if (!project || !detail || !pending) return;
    const ops = pending.ops as AnimOp[];
    void run(() => commitOps(project.id, ops, detail))
      .then((ok) => {
        if (ok) {
          useApp.getState().setPendingEdit(null);
          patchSession({ stagedOpsJson: null,
            note: `${pending.proposal.summary} — applied; Undo is ` +
              "available in the workspace header" });
        }
      });
  };

  const rePreview = () => {
    if (!project || !detail || !pending) return;
    const ops = pending.ops as AnimOp[];
    setError(null); setBusy(true);
    void previewOps(project.id, ops, detail)
      .then((proposal) => {
        useApp.getState().setPendingEdit({
          workspace: pending.workspace, ops: pending.ops, proposal,
          timelineId: detail.id, timelineRevision: detail.revision });
        if (pending.workspace === "assistant") {
          patchSession({ stagedOpsJson: canonicalJson(ops) });
        }
      })
      .catch((e) =>
        setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };

  const interpret = () => {
    const text = session.prompt.trim();
    if (!text) return;
    /* AVEP-P4 — prompts addressing the rendered preview ('render
     * preview', 'clear preview cache', 'preview segments') route to
     * the bounded preview grammar: action + quality + interval → ONE
     * governed command. Timeline-scoped (no clip needed); checked
     * first so explicit preview wording never reaches the clip-
     * scoped grammars. Ambiguity becomes issues, never mutations. */
    if (PREVIEW_TRIGGER.test(text) && detail) {
      /* the renderable program end — audio-tail frames have no
       * picture and can never satisfy the backend admission bound. */
      const progEnd = visualProgramEnd(detail);
      const pinFrame = Math.max(0, Math.min(
        frame, Math.max(0, progEnd - 1)));
      const pi = parsePreviewIntent(text, {
        playheadFrame: pinFrame,
        programEnd: progEnd,
        fps: fps || 24 });
      const pPlan = planPreview(pi, {
        playheadFrame: pinFrame,
        programEnd: progEnd,
        maxSegmentFrames: PREVIEW_MAX_SEGMENT_FRAMES });
      setParsed({ recipe: null, overrides: {},
        understood: pi.understood,
        issues: [...pi.issues, ...pPlan.issues] });
      if (pPlan.ok && (pPlan.command || pPlan.mode != null
                       || pPlan.coverage)) {
        const discarded = discardAssistantStaged();
        setPreviewStepProposal(null);
        patchSession({
          graphRequest: null, presetRequest: null,
          spatialRequest: null, cameraRequest: null,
          followRequest: null, trackRequest: null, maskRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
          previewRequest: {
            label: pPlan.label, command: pPlan.command,
            startFrame: pPlan.startFrame, endFrame: pPlan.endFrame,
            profile: pPlan.profile,
            mode: pPlan.mode, coverage: pPlan.coverage,
            pinnedFrame: pinFrame, timelineId: detail.id },
          note: discarded ?? (pPlan.explain.join(" ") || null),
          ...(discarded ? { stagedOpsJson: null } : {}) });
      }
      return;
    }
    /* AVEP-3-I3 — prompts addressing the virtual camera route to the
     * bounded camera grammar: framing/motion/value/duration/easing/
     * target/assignment → an ORDERED governed plan (create → ops →
     * assign). Ambiguity and unsupported wording become issues,
     * never mutations. Camera vocabulary is specific ('camera',
     * 'close-up', 'push in', 'establishing', 'roll', 'tilt') so this
     * never steals spatial/graph requests. */
    /* AVEP-3-I3 — presets and cameras share motion vocabulary
     * ('push-in', 'pull-back', 'cinematic'). The preset library is the
     * more specific resolver — it matches prompt text against ACTUAL
     * named rows — so it claims those prompts UNLESS the user says
     * 'camera' explicitly, which is the camera grammar's disambiguator.
     * Runs before the camera branch for exactly that reason. */
    if (PRESET_TRIGGER.test(text) && clip && detail &&
        (presetLib.length > 0 || /\bpresets?\b/i.test(text)) &&
        !/\bcameras?\b/i.test(text) && !FOLLOW_TRIGGER.test(text)) {
      const pp = parsePresetIntent(text, presetLib,
        { fps: fps || 24, extent, clipLocal });
      if (!pp.preset) {
        setParsed({ recipe: null, overrides: {},
          understood: pp.understood, issues: pp.issues });
        return;
      }
      stagePresetRequest(pp.preset, pp.overrides);
      return;
    }
    /* AVEP-4-I3 — prompts addressing tracking-assisted cameras route
     * to the bounded tracking-camera grammar: the 12 recipe families
     * (follow/center/thirds/smooth/group/zoom/conservative/hold/
     * authored/reacquire/override) + bounded overrides → an ORDERED
     * governed plan (create → ops). A binding binds to the clip's
     * resolved camera (or 'on camera NAME') and targets TRACKS —
     * never fabricated; a prompt with no resolvable tracks issues
     * honestly. Checked BEFORE the follow grammar — 'follow the
     * tracked subject' names a track observation, not a clip. */
    if (TRACKCAM_TRIGGER.test(text) && clip && detail) {
      const ti = parseTrackCamIntent(text);
      const resolvedCamId = clip.camera?.camera?.id
        ?? cameraLib[0]?.id ?? null;
      const clipTracks = trackLib.filter(
        (t) => t.clip_id === clip.id ||
          (t.clip_id == null &&
           t.source_asset_id === clip.source_asset_id));
      const tcPlan = planTrackCamera(ti, {
        existingCameras: cameraLib,
        boundCameraIds: trackCamLib.map((b) => b.camera_id),
        resolvedCameraId: resolvedCamId,
        tracks: clipTracks.map((t) => ({
          id: t.id, name: t.name, enabled: t.enabled,
          clip_id: t.clip_id })),
        clipId: clip.id,
        timelineId: detail.id,
        clipTrackIds: clipTracks.map((t) => t.id) });
      setParsed({ recipe: null, overrides: {},
        understood: ti.understood,
        issues: [...ti.issues, ...tcPlan.issues] });
      if (tcPlan.ok) {
        const discarded = discardAssistantStaged();
        setTrackCamStepProposal(null);
        patchSession({
          graphRequest: null, presetRequest: null,
          spatialRequest: null, cameraRequest: null,
          followRequest: null, previewRequest: null,
          trackRequest: null, maskRequest: null,
          trackCamRequest: {
            label: tcPlan.steps.map((s) => s.label).join(" → "),
            ops: tcPlan.ops.map((o) => ({ ...o })),
            stepLabels: tcPlan.steps.map((s) => s.label),
            stepCommands: tcPlan.steps.map((s) => s.command),
            stepIndex: 0,
            targetCameraId: tcPlan.targetCameraId!,
            createdBindingId: null,
            targetTrackIds: tcPlan.targetTrackIds,
            timelineId: tcPlan.timelineId,
            clipId: clip.id },
          note: discarded ?? tcPlan.explain[0] ?? null,
          ...(discarded ? { stagedOpsJson: null } : {}) });
      }
      return;
    }
    /* AVEP-3-I4 — prompts addressing camera follows route to the
     * bounded follow grammar: mode/framing/fallback/axes/zoom/enable
     * → an ORDERED governed plan (create → ops). A follow binds to
     * the clip's resolved camera (or 'on camera NAME') and targets
     * the selected clip. Checked before the camera grammar — 'follow
     * … on camera NAME' names a camera but is follow intent. */
    if (FOLLOW_TRIGGER.test(text) && clip && detail) {
      const fi = parseFollowIntent(text);
      const resolvedCamId = clip.camera?.camera?.id
        ?? cameraLib[0]?.id ?? null;
      const fPlan = planFollow(fi, {
        existingCameras: cameraLib,
        followedCameraIds: followLib.map((f) => f.camera_id),
        resolvedCameraId: resolvedCamId,
        clipId: clip.id });
      setParsed({ recipe: null, overrides: {},
        understood: fi.understood,
        issues: [...fi.issues, ...fPlan.issues] });
      if (fPlan.ok) {
        const discarded = discardAssistantStaged();
        setFollowStepProposal(null);
        patchSession({
          graphRequest: null, presetRequest: null,
          spatialRequest: null, cameraRequest: null,
          previewRequest: null, trackRequest: null, maskRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
          followRequest: {
            label: fPlan.steps.map((s) => s.label).join(" → "),
            ops: fPlan.ops.map((o) => ({ ...o })),
            stepLabels: fPlan.steps.map((s) => s.label),
            stepCommands: fPlan.steps.map((s) => s.command),
            stepIndex: 0,
            targetCameraId: fPlan.targetCameraId!,
            createdFollowId: null,
            clipId: clip.id },
          note: discarded ?? fPlan.explain[0] ?? null,
          ...(discarded ? { stagedOpsJson: null } : {}) });
      }
      return;
    }
    /* AVEP-4-I5 — prompts addressing compositing route to the
     * bounded composite grammar: the twelve mandated recipe intents →
     * an ORDERED governed plan (composite.set/matte/ops/reset +
     * supporting timeline commands). Checked BEFORE the mask grammar
     * — 'alpha matte'/'luma matte' is compositing intent, while bare
     * mask-authoring vocabulary keeps routing there. No step writes
     * mask or tracking rows. */
    if (COMPOSITE_TRIGGER.test(text) &&
        !COMPOSITE_MASK_GUARD.test(text) && clip && detail) {
      const ci = parseCompositeIntent(text);
      const layer = clip.composite?.layer ?? null;
      const visTracks = detail.tracks
        .filter((t) => t.kind !== "audio")
        .sort((a, b) => a.position - b.position);
      /* canonical layer order — track position asc = bottom→top. */
      const ordered = detail.clips
        .filter((c) => c.id !== clip.id)
        .map((c) => ({ c, t: detail.tracks.find(
            (x) => x.id === c.track_id)! }))
        .filter((r) => r.t && r.t.kind !== "audio")
        .sort((a, b) => b.t.position - a.t.position
          || a.c.start_frames - b.c.start_frames);
      const myTrack = detail.tracks.find(
        (t) => t.id === clip.track_id);
      const edges = new Map<string, string>();
      for (const c of detail.clips) {
        const l = c.composite?.layer;
        if (c.id !== clip.id && l?.enabled && l.matte
            && l.matte.mode !== "none" && l.matte.source_clip_id) {
          edges.set(c.id, l.matte.source_clip_id);
        }
      }
      /* candidates exclude cycle-closing edges — the same DAG rule
       * composite.check_matte_graph enforces server-side. */
      const reachesMe = (from: string) => {
        let cur = from; const seen = new Set<string>([from]);
        while (edges.has(cur)) {
          cur = edges.get(cur)!;
          if (cur === clip.id) return true;
          if (seen.has(cur)) return false;
          seen.add(cur);
        }
        return false;
      };
      const candidates = ordered
        .filter((r) => !reachesMe(r.c.id))
        .map((r) => ({ id: r.c.id,
          label: `${r.t.name} · ${r.c.source_asset_id.slice(-6)}` }));
      const myIdx = myTrack
        ? visTracks.findIndex((t) => t.id === myTrack.id) : -1;
      const laneClips = (tid: string | undefined) =>
        tid ? detail.clips.filter((c) => c.track_id === tid) : [];
      const belowLane = myIdx >= 0 ? visTracks[myIdx + 1] : undefined;
      const aboveLane = myIdx >= 0 ? visTracks[myIdx - 1] : undefined;
      const cPlan = planComposite(ci, {
        clipId: clip.id,
        hasLayer: !!layer,
        layerEnabled: !!layer && layer.enabled !== false,
        locked: !!layer?.locked,
        blendMode: layer?.blend_mode ?? "normal",
        matteMode: layer?.matte?.mode ?? "none",
        belowId: laneClips(belowLane?.id)[0]?.id
          ?? candidates[0]?.id ?? null,
        aboveId: laneClips(aboveLane?.id)[0]?.id ?? null,
        candidates,
        timelineId: detail.id,
        pin: { expected_timeline: { id: detail.id,
          revision: detail.revision } },
        rampFrames: Math.max(1,
          Math.round(detail.fps_num / detail.fps_den)),
      });
      setParsed({ recipe: null, overrides: {},
        understood: ci.understood,
        issues: [...ci.issues, ...cPlan.issues] });
      if (cPlan.ok) {
        const discarded = discardAssistantStaged();
        setCompositeStepProposal(null);
        patchSession({
          graphRequest: null, presetRequest: null,
          spatialRequest: null, cameraRequest: null,
          previewRequest: null, trackRequest: null, maskRequest: null,
          trackCamRequest: null, trackingWsRequest: null,
          compositeRequest: {
            label: cPlan.steps.map((s) => s.label).join(" → "),
            recipe: cPlan.recipe!,
            steps: cPlan.steps.map((s) => ({
              label: s.label, command: s.command,
              ...(s.ops ? { ops: s.ops.map((o) => ({ ...o })) } : {}),
              ...(s.payload
                ? { payload: { ...s.payload } } : {}),
              ...(s.navTab ? { navTab: s.navTab } : {}),
              ...(s.explain ? { explain: [...s.explain] } : {}),
            })),
            stepIndex: 0,
            targetClipId: cPlan.targetClipId,
            sourceClipId: cPlan.sourceClipId,
            clipId: clip.id,
            timelineId: detail.id },
          note: discarded ?? cPlan.explain[0] ?? null,
          ...(discarded ? { stagedOpsJson: null } : {}) });
      }
      return;
    }
    /* AVEP-4-I2 — prompts addressing masking route to the bounded
     * mask grammar: shape create/props/combine/invert/stack order/
     * keys/correction/bind/lost-policy → an ORDERED governed plan
     * (create → ops → reorder → duplicate → delete). Checked BEFORE
     * the track grammar — 'bind the mask to track X' names a track
     * but is mask intent; tracking prompts without a mask word are
     * untouched. No step writes tracking rows — binding reads them. */
    if (MASK_TRIGGER.test(text) && !MASK_GUARD.test(text) &&
        clip && detail) {
      const mi = parseMaskIntent(text);
      const selRow = maskLib.find((m) => m.id === editMaskId)
        ?? maskLib[0] ?? null;
      if (!clipProbe && !maskLib.length &&
          mi.overrides.createKind) {
        setParsed({ recipe: null, overrides: {},
          understood: mi.understood,
          issues: [...mi.issues,
            "the clip's source probe is not resolved yet — retry in " +
            "a moment; the planner never guesses source geometry"] });
        return;
      }
      /* pin-correction needs a real evaluated shape — only a mask
       * with no animation/binding evaluates identically to its
       * stored base shape; anything else issues honestly. */
      const selDoc = selRow?.doc;
      const animKeys = Object.values(selDoc?.animation ?? {})
        .some((k) => (k as unknown[]).length > 0);
      const bound = !!selDoc?.binding?.enabled;
      const evalShape = selDoc && !animKeys && !bound
        ? selDoc.shape as MaskShape : null;
      const mPlan = planMask(mi, {
        masks: maskLib.map((m) => ({
          id: m.id, name: m.name, enabled: m.enabled,
          revision: m.revision,
          kind: (m.doc?.shape?.kind as string) ?? "?" })),
        selectedMaskId: editMaskId,
        srcFrame: Math.max(0, clip.in_frame + clipLocal),
        sourceW: clipProbe?.w ?? 0,
        sourceH: clipProbe?.h ?? 0,
        tracks: trackLib
          .filter((t) => t.source_asset_id === clip.source_asset_id)
          .map((t) => ({ id: t.id, name: t.name, kind: t.kind })),
        evalShape });
      setParsed({ recipe: null, overrides: {},
        understood: mi.understood,
        issues: [...mi.issues, ...mPlan.issues] });
      if (mPlan.ok) {
        const discarded = discardAssistantStaged();
        setMaskStepProposal(null);
        patchSession({
          graphRequest: null, presetRequest: null,
          spatialRequest: null, cameraRequest: null,
          followRequest: null, previewRequest: null,
          trackRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
          maskRequest: {
            label: mPlan.steps.map((s) => s.label).join(" → "),
            ops: mPlan.ops.map((o) => ({ ...o })),
            stepLabels: mPlan.steps.map((s) => s.label),
            stepCommands: mPlan.steps.map((s) => s.command),
            create: mPlan.create
              ? ({ ...mPlan.create } as Record<string, unknown>)
              : null,
            reorder: mPlan.reorder ? [...mPlan.reorder] : null,
            stepIndex: 0,
            createdMaskId: null,
            targetMaskId: mPlan.targetMaskId,
            clipId: clip.id },
          note: discarded ?? mPlan.explain[0] ?? null,
          ...(discarded ? { stagedOpsJson: null } : {}) });
      }
      return;
    }
    /* AVEP-4-I1 — prompts addressing tracking route to the bounded
     * track grammar: kind/anchor/method/direction/interval/
     * correction/mark/clear/enable/retrack/delete → an ORDERED
     * governed plan (create → ops → run). The lane-vocabulary guard
     * keeps 'audio track'/'video track'/lane requests out; camera
     * follows claim 'follow' before this — 'track the subject on
     * camera X' is camera-follow intent. The run step queues a job
     * whose proposal is applied from the Tracking panel, never
     * auto-committed. */
    if (TRACK_TRIGGER.test(text) && !TRACK_LANE_GUARD.test(text) &&
        clip && detail) {
      const ti = parseTrackIntent(text);
      const clipTracks = trackLib.filter(
        (t) => t.clip_id === clip.id ||
          (t.clip_id == null &&
           t.source_asset_id === clip.source_asset_id));
      const selTrack = clipTracks[0] ?? null;
      if (!clipProbe && !selTrack) {
        setParsed({ recipe: null, overrides: {},
          understood: ti.understood,
          issues: [...ti.issues,
            "the clip's source probe is not resolved yet — retry in " +
            "a moment; the planner never guesses source geometry"] });
        return;
      }
      const tPlan = planTrack(ti, {
        existingTracks: clipTracks.map((t) => ({
          id: t.id, name: t.name, enabled: t.enabled,
          revision: t.revision })),
        clipLocal: Math.max(0, clip.in_frame + clipLocal),
        sourceFrames: clipProbe?.frames ?? clip.src_frames ?? 1,
        sourceW: clipProbe?.w ?? 0,
        sourceH: clipProbe?.h ?? 0,
        /* a pin-correction prompt needs the live evaluation — the
         * plan issues honestly rather than invent a position. */
        evalPoint: null, evalRect: null,
        defaultMethod: (selTrack?.doc?.method as
          Parameters<typeof planTrack>[1]["defaultMethod"]) ??
          DEFAULT_TRACK_METHOD });
      setParsed({ recipe: null, overrides: {},
        understood: ti.understood,
        issues: [...ti.issues, ...tPlan.issues] });
      if (tPlan.ok) {
        const discarded = discardAssistantStaged();
        setTrackStepProposal(null);
        patchSession({
          graphRequest: null, presetRequest: null,
          spatialRequest: null, cameraRequest: null,
          followRequest: null, previewRequest: null,
          trackRequest: {
            label: tPlan.steps.map((s) => s.label).join(" → "),
            ops: tPlan.ops.map((o) => ({ ...o })),
            stepLabels: tPlan.steps.map((s) => s.label),
            stepCommands: tPlan.steps.map((s) => s.command),
            create: tPlan.create
              ? ({ ...tPlan.create } as Record<string, unknown>)
              : null,
            run: tPlan.run
              ? { fromFrame: tPlan.run.fromFrame,
                  toFrame: tPlan.run.toFrame,
                  direction: tPlan.run.direction,
                  retrack: tPlan.run.command === "track.retrack" }
              : null,
            stepIndex: 0,
            createdTrackId: null,
            targetTrackId: tPlan.targetTrackId,
            source: clipProbe
              ? { assetId: clipProbe.assetId, w: clipProbe.w,
                  h: clipProbe.h, frames: clipProbe.frames }
              : { assetId: clip.source_asset_id, w: 0, h: 0,
                  frames: clip.src_frames ?? 0 },
            clipId: clip.id },
          note: discarded ?? tPlan.explain[0] ?? null,
          ...(discarded ? { stagedOpsJson: null } : {}) });
      }
      return;
    }
    /* AVEP-4-I4 — prompts addressing workspace navigation, review
     * filters, explicit-coordinate corrections and state
     * explanations route to the bounded tracking-workspace grammar —
     * the families the domain grammars intentionally do not cover.
     * Checked AFTER every governed grammar so 'correct the track at
     * frame 9', 'bind the mask', 'smooth the camera' keep their
     * established routing; this grammar only handles nav/filter/
     * explain plus coordinate-explicit correction. */
    if (TRACKING_WS_TRIGGER.test(text) && clip && detail) {
      const ti = parseTrackingWsIntent(text);
      const selRow = trackLib.find((t) => t.id === trackId)
        ?? trackLib.find((t) => t.clip_id === clip.id
          || (t.clip_id == null
            && t.source_asset_id === clip.source_asset_id))
        ?? null;
      const srcFrame = clip.in_frame + clipLocal;
      const wPlan = planTrackingWs(ti, {
        clip, detail, track: selRow, srcFrame,
        srcFrames: clipProbe?.frames ?? clip.src_frames ?? 0 });
      setParsed({ recipe: null, overrides: {},
        understood: ti.understood,
        issues: [...ti.issues, ...wPlan.issues] });
      if (wPlan.ok) {
        const discarded = discardAssistantStaged();
        setTrackWsStepProposal(null);
        patchSession({
          graphRequest: null, presetRequest: null,
          spatialRequest: null, cameraRequest: null,
          followRequest: null, previewRequest: null,
          trackRequest: null, maskRequest: null,
          trackCamRequest: null, trackingWsRequest: {
            label: wPlan.label,
            steps: wPlan.steps.map((s) => ({ ...s })),
            stepIndex: 0,
            createdMaskId: null, createdBindingId: null,
            targetTrackId: wPlan.targetTrackId,
            clipId: clip.id, timelineId: detail.id },
          note: discarded ?? wPlan.explain[0] ?? null,
          ...(discarded ? { stagedOpsJson: null } : {}) });
      }
      return;
    }
    if (CAMERA_TRIGGER.test(text) && clip && detail) {
      const ci = parseCameraIntent(text, fps || 24);
      const assigns = detail.camera_assignments ?? [];
      const shotAssign = clip.shot_id
        ? assigns.find((a) => a.shot_id === clip.shot_id) ?? null
        : null;
      const fallbackAssign =
        assigns.find((a) => a.shot_id === null) ?? null;
      const cPlan = planCamera(ci, {
        compW: project?.width || 1920,
        compH: project?.height || 1080,
        clipLocal: Math.max(0, clipLocal),
        extentFrames: Math.max(1, extent),
        existingCameras: cameraLib,
        hasShot: !!clip.shot_id,
        shotCameraId: shotAssign?.camera_id ?? null,
        fallbackCameraId: fallbackAssign?.camera_id ?? null,
        /* 'assign …' without a named target reuses the camera that
         * already resolves for this clip (its shot or fallback
         * assignment), else the first library row — the plan label
         * discloses exactly which. */
        selectedCameraId: clip.camera?.camera?.id
          ?? cameraLib[0]?.id ?? null });
      setParsed({ recipe: null, overrides: {},
        understood: ci.understood,
        issues: [...ci.issues, ...cPlan.issues] });
      if (cPlan.ok) {
        const discarded = discardAssistantStaged();
        setCameraStepProposal(null);
        patchSession({
          graphRequest: null, presetRequest: null,
          spatialRequest: null, followRequest: null,
          previewRequest: null, trackRequest: null, maskRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
          cameraRequest: {
            label: cPlan.steps.map((s) => s.label).join(" → "),
            ops: cPlan.ops.map((o) => ({ ...o })),
            assign: cPlan.assign,
            stepLabels: cPlan.steps.map((s) => s.label),
            stepCommands: cPlan.steps.map((s) => s.command),
            stepIndex: 0,
            createdCameraId: null,
            targetCameraId: cPlan.targetCameraId,
            newCameraName: cPlan.newCameraName,
            clipId: clip.id,
            shotId: clip.shot_id ?? null },
          note: discarded ?? cPlan.explain[0] ?? null,
          ...(discarded ? { stagedOpsJson: null } : {}) });
      }
      return;
    }
    /* AVEP-3-I2 — prompts addressing spatial motion route to the
     * bounded spatial grammar: shape/direction/duration/easing/mode/
     * orientation/reverse → an ORDERED governed plan. Ambiguity and
     * unsupported wording become issues, never mutations. */
    if (SPATIAL_TRIGGER.test(text) && clip && detail) {
      const sp = parseSpatialIntent(text, fps || 24);
      const spPlan = sp.shape
        ? planSpatial(sp, {
            compW: project?.width || 1920,
            compH: project?.height || 1080,
            extentFrames: Math.max(1, extent),
            clipStartLocal: Math.max(0, clipLocal), fps: fps || 24,
            hasBinding: !!clip.spatial?.binding })
        : null;
      setParsed({ recipe: null, overrides: {},
        understood: sp.understood,
        issues: [...sp.issues, ...(spPlan?.issues ?? [])] });
      if (spPlan?.ok) {
        const discarded = discardAssistantStaged();
        setSpatialStepProposal(null);
        patchSession({
          graphRequest: null, presetRequest: null, cameraRequest: null,
          followRequest: null, previewRequest: null,
          trackRequest: null, maskRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
          spatialRequest: {
            label: spPlan.steps.map((s) => s.label).join(" → "),
            geometry: spPlan.geometry as unknown as
              Record<string, unknown>,
            ops: spPlan.ops.map((o) => ({ ...o, clip_id: clip.id })),
            stepLabels: spPlan.steps.map((s) => s.label),
            stepIndex: 0, createdPathId: null,
            clipId: clip.id },
          note: discarded ?? spPlan.explain[0] ?? null,
          ...(discarded ? { stagedOpsJson: null } : {}) });
      }
      return;
    }
    /* I2-QM (R03) — prompts addressing the graph selection route to
     * the bounded graph grammar; resolved ops pin the canonical
     * selection AT INTERPRET TIME (a later selection change cannot
     * redirect the request — divergence is disclosed below). */
    if (GRAPH_TRIGGER.test(text)) {
      const gp = parseGraphIntent(text, gctx);
      let issues = gp.issues;
      let act: ReturnType<typeof graphValueAction> | null = null;
      if (gp.transform && clip && detail) {
        /* AVEP-2-I3 — advanced-operation request: resolve against the
         * pinned canonical selection (transformGraphAction refuses
         * absent selection/clipboard rather than redirecting). */
        const all = selForGraph?.keys.length ? selForGraph.keys
          : gctx ? [{ channelId: gctx.channel.id, keyId: gctx.key.id,
                      param: gctx.sel.param }] : [];
        const res = transformGraphAction(clip, detail, all,
          gp.transform, animClipboard.get(), clipLocal);
        issues = [...issues, ...res.issues];
        setParsed({ recipe: null, overrides: {},
          understood: gp.understood, issues });
        if (!res.action) return;
        const discarded = discardAssistantStaged();
        const first = all[0];
        patchSession({ presetRequest: null, cameraRequest: null,
          followRequest: null, previewRequest: null,
          trackRequest: null, maskRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
          graphRequest: {
            label: res.action.label,
            ops: res.action.ops as Record<string, unknown>[],
            target: first
              ? { channelId: first.channelId, keyId: first.keyId,
                  param: first.param }
              : { channelId: "", keyId: "", param: "" },
            count: res.action.ops.length },
          note: discarded,
          ...(discarded ? { stagedOpsJson: null } : {}) });
        return;
      }
      if (gp.actionId && gctx) {
        const all = selForGraph!.keys.length ? selForGraph!.keys
          : [{ channelId: gctx.channel.id, keyId: gctx.key.id,
               param: gctx.sel.param }];
        act = gp.actionId === "set-value"
          ? graphValueAction(gctx, gp.value ?? NaN)
          : planGraphActions(gctx, all)
              .find((a) => a.id === gp.actionId) ?? null;
        if (!act || !act.ops.length) {
          issues = [...issues, `the requested action does not apply ` +
            `to key ${gctx.key.id} as committed`];
          act = null;
        }
      }
      setParsed({ recipe: null, overrides: {},
        understood: gp.understood, issues });
      if (!act) return;
      const discarded = discardAssistantStaged();
      patchSession({ presetRequest: null, cameraRequest: null,
        followRequest: null, previewRequest: null,
        trackRequest: null, maskRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
        graphRequest: {
          label: act.label,
          ops: act.ops as Record<string, unknown>[],
          target: { channelId: gctx!.channel.id, keyId: gctx!.key.id,
            param: gctx!.sel.param },
          count: act.ops.length },
        note: discarded,
        ...(discarded ? { stagedOpsJson: null } : {}) });
      return;
    }
    const p = parseIntent(text, fps || 24);
    setParsed(p);
    // A prompt that names a recipe replaces the whole request
    // (recipe + its parsed overrides); a prompt with only overrides
    // retunes the current recipe; one that parses to neither leaves
    // the request untouched (its issues are just shown).
    const recipe = p.recipe ?? session.recipeId;
    const overrides = (p.recipe || Object.keys(p.overrides).length)
      ? p.overrides : session.overrides as Overrides;
    // Changing the request invalidates any approval staged from the
    // previous one — a fresh preview is required.
    const changed = recipe !== session.recipeId ||
      canonicalJson(overrides) !== canonicalJson(session.overrides);
    const discarded = changed ? discardAssistantStaged() : null;
    patchSession({
      recipeId: recipe,
      overrides: overrides as Record<string, unknown>,
      graphRequest: null, presetRequest: null, cameraRequest: null,
      followRequest: null, previewRequest: null, trackRequest: null, maskRequest: null, trackCamRequest: null, trackingWsRequest: null, compositeRequest: null,
      note: discarded,
      ...(discarded ? { stagedOpsJson: null } : {}) });
  };

  const staleError = !!error && isStaleError(error);

  if (!open) {
    return (
      <button onClick={() => setOpen(true)}
        aria-label="Open the assistant"
        title="Assistant — local rule-based animation help"
        className="flex w-10 shrink-0 flex-col items-center gap-2 border-l border-line bg-panel/60 py-3 text-muted hover:text-teal"
        data-testid="assistant-collapsed">
        <span aria-hidden>✦</span>
        <span className="text-[9px] tracking-wide [writing-mode:vertical-rl]">
          Assistant
        </span>
      </button>
    );
  }

  return (
    <aside className="flex w-80 shrink-0 flex-col border-l border-line bg-panel/60"
      data-testid="assistant-panel" aria-label="Assistant panel">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-faint">
          Assistant
        </h2>
        <span className="rounded border border-line px-1 text-[9px] text-faint"
          title="Local deterministic recommendations — no external AI">
          local · rule-based
        </span>
        <button onClick={() => setOpen(false)} aria-label="Collapse the assistant"
          className="ml-auto text-muted hover:text-fg">⨉</button>
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3 text-[11px]">
        {/* shared editing context */}
        <section className="rounded border border-line bg-card p-2"
          data-testid="assistant-context">
          <h3 className="text-[10px] font-semibold uppercase text-faint">
            Working on
          </h3>
          {!detail || !clip ? (
            <p className="mt-1 text-muted">
              {!tlId
                ? "No timeline selected — pick one in any editing workspace."
                : detail && !clip
                  ? `Timeline ${detail.name} (r${detail.revision}) — ` +
                    "pick a clip to get animation suggestions."
                  : "Loading context…"}
            </p>
          ) : (
            <div className="mt-1 space-y-0.5 text-muted">
              <p>Timeline <strong className="text-fg">{detail.name}</strong>
                {" "}r{detail.revision} · {fps.toFixed(2)} fps</p>
              <p>Clip <strong className="text-fg">{clip.id.slice(-6)}</strong>
                {" · clip-local "}{clipLocal}f of {Math.round(extent)}f
                {clipIds.length > 1 ? ` · ${clipIds.length} clips selected` : ""}
                {trackId ? ` · track ${trackId.slice(-6)}` : ""}</p>
              <p>{(clip.animation?.channels ?? []).length} animation
                channel(s)
                {(clip.animation?.channels ?? [])
                  .filter((c) => c.enabled && c.keys.length > 0)
                  .length
                  ? ` (${clip.animation!.channels
                      .filter((c) => c.enabled && c.keys.length > 0)
                      .map((c) => c.param).join(", ")})`
                  : " — all neutral"}</p>
              {/* I2 — graph selection context: the focused curve-graph
                  keyframe published by the Animation workspace. */}
              {selForGraph && (
                <p data-testid="assistant-graph-context">
                  Graph selection: <strong className="text-fg">
                    {selForGraph.param}</strong> key {selForGraph.keyId}
                  {selForGraph.count > 1
                    ? ` · ${selForGraph.count} keys selected` : ""}
                </p>
              )}
              <p className="text-faint">Viewing: {WORKSPACE_LABEL[tab] ?? tab}</p>
            </div>
          )}
        </section>

        {error && (
          <p role="alert" className="flex items-start gap-2 rounded border border-red-500/40 bg-red-500/10 px-2 py-1.5 text-red-300">
            <span className="min-w-0 flex-1">{error}</span>
            {staleError && (
              <button onClick={() => { setError(null);
                  refreshDetail().catch(() => {}); }}
                className="shrink-0 rounded border border-red-400/50 px-1.5 py-0.5 text-[9px] text-red-200 hover:text-white">
                Refresh</button>
            )}
          </p>
        )}
        {session.note && (
          <p className="rounded border border-teal/40 bg-teal/5 px-2 py-1.5 text-teal"
            data-testid="assistant-note">{session.note}</p>
        )}

        {/* I2-QM (R03) — substantive graph-context integration: the
            bounded governed actions that apply to the ACTUAL selected
            key (identity, interp, tangent modes, domain, pending
            state). Resolved requests pin the canonical target at
            interpret time; staged changes are disclosed, never
            mistaken for committed state. */}
        {clip && selForGraph && (
          <section className="rounded border border-line bg-card p-2"
            data-testid="assistant-graph">
            <h3 className="text-[10px] font-semibold uppercase text-faint">
              Graph selection
            </h3>
            {gctx ? (
              <div className="mt-1 space-y-1 text-muted">
                <p>
                  <strong className="text-fg">{gctx.sel.param}</strong>
                  {" key "}{gctx.key.id}
                  {" · frame "}{Number.isFinite(gctx.frame)
                    ? Math.round(gctx.frame * 100) / 100 : "—"}
                  {" · "}{gctx.channel.time_domain} domain
                  {gctx.sel.count > 1
                    ? ` · ${gctx.sel.count} keys selected` : ""}
                </p>
                <p>
                  interp <strong className="text-fg">{gctx.key.interp}</strong>
                  {" · tangents in:"}
                  {String((gctx.key.curve as Record<string, unknown>
                    | undefined)?.in &&
                    String(((gctx.key.curve as Record<string, unknown>)
                      .in as Record<string, unknown>).mode ?? "auto")
                    || "auto")}
                  {" out:"}
                  {String((gctx.key.curve as Record<string, unknown>
                    | undefined)?.out &&
                    String(((gctx.key.curve as Record<string, unknown>)
                      .out as Record<string, unknown>).mode ?? "auto")
                    || "auto")}
                  {gctx.unified ? " (unified)" : ""}
                </p>
                {gctx.pending && (
                  <p className="text-amber-300"
                    data-testid="assistant-graph-pending">
                    staged under the pending proposal — committed state
                    shown here; the proposal panel holds the staged
                    change
                  </p>
                )}
                {session.graphRequest &&
                    session.graphRequest.target.keyId !== gctx.key.id && (
                  <p className="text-amber-300"
                    data-testid="assistant-graph-diverged">
                    selection moved — the resolved request stays pinned
                    to key {session.graphRequest.target.keyId};
                    re-interpret to retarget
                  </p>
                )}
                <div className="flex flex-wrap gap-1 pt-0.5"
                  data-testid="assistant-graph-actions">
                  {gactions.map((a) => (
                    <button key={a.id} title={a.why}
                      onClick={() => {
                        const discarded = discardAssistantStaged();
                        patchSession({
                          graphRequest: {
                            label: a.label,
                            ops: a.ops as Record<string, unknown>[],
                            target: {
                              channelId: gctx.channel.id,
                              keyId: gctx.key.id,
                              param: gctx.sel.param },
                            count: a.ops.length },
                          note: discarded,
                          ...(discarded ? { stagedOpsJson: null } : {}) });
                      }}
                      aria-pressed={
                        session.graphRequest?.label === a.label &&
                        session.graphRequest.target.keyId === gctx.key.id}
                      className={clsx("rounded border px-2 py-0.5",
                        session.graphRequest?.label === a.label &&
                          session.graphRequest.target.keyId === gctx.key.id
                          ? "border-teal bg-teal/10 text-teal"
                          : "border-line text-muted hover:text-fg")}>
                      {a.label}
                    </button>
                  ))}
                </div>
                {session.graphRequest && (
                  <div className="rounded border border-line/60 bg-panel/50 p-2"
                    data-testid="assistant-graph-plan">
                    <p className="text-muted">
                      {session.graphRequest.label} — {`${
                        session.graphRequest.count}`} governed
                      op{session.graphRequest.count === 1 ? "" : "s"} on
                      key {session.graphRequest.target.keyId}
                      {" "}(channel {session.graphRequest.target.channelId})
                    </p>
                    <button disabled={busy}
                      onClick={() => previewOpsList(
                        session.graphRequest!.ops as AnimOp[])}
                      className="mt-1.5 rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                      data-testid="assistant-graph-preview">
                      Preview this graph edit
                    </button>
                  </div>
                )}
              </div>
            ) : (
              <p className="mt-1 text-muted">
                the published selection no longer matches a committed
                key — reselect in the curve graph
              </p>
            )}
          </section>
        )}

        {/* recommendations */}
        {clip && (
          <section className="rounded border border-line bg-card p-2"
            data-testid="assistant-recipes">
            <h3 className="text-[10px] font-semibold uppercase text-faint">
              Suggested animations
            </h3>
            <div className="mt-1.5 flex flex-wrap gap-1">
              {RECIPES.map((r) => (
                <button key={r.id}
                  onClick={() => pickRecipe(
                    session.recipeId === r.id ? null : r.id)}
                  aria-pressed={session.recipeId === r.id}
                  title={r.summary}
                  className={clsx("rounded border px-2 py-0.5",
                    session.recipeId === r.id
                      ? "border-teal bg-teal/10 text-teal"
                      : "border-line text-muted hover:text-fg")}>
                  {r.label}
                </button>
              ))}
            </div>
            {plan && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-plan">
                {plan.explain.map((l, i) => (
                  <p key={i} className="text-muted">{l}</p>
                ))}
                {plan.conflicts.map((l, i) => (
                  <p key={i} className="mt-1 text-amber-300">{l}</p>
                ))}
                {plan.issues.map((l, i) => (
                  <p key={i} className="mt-1 text-red-300">{l}</p>
                ))}
                {plan.ok && (
                  <button disabled={busy}
                    onClick={previewPlan}
                    className="mt-2 rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                    data-testid="assistant-preview">
                    Preview this animation
                  </button>
                )}
              </div>
            )}
            {/* AVEP-2-I4 — contextual preset recommendations, ranked
                against this clip's actual channels/extent; clicking
                pins a presetRequest (still preview→approval→commit). */}
            {presetRecs.length > 0 && (
              <div className="mt-2" data-testid="assistant-presets">
                <h4 className="text-[10px] font-semibold uppercase text-faint">
                  Suggested presets</h4>
                <ul className="mt-1 space-y-1">
                  {presetRecs.map(({ preset, reasons, suggested }) => (
                    <li key={preset.id}>
                      <button
                        onClick={() => stagePresetRequest(preset, {
                          duration: suggested.duration,
                          atFrame: suggested.atFrame })}
                        aria-pressed={
                          session.presetRequest?.presetId === preset.id}
                        title={preset.description}
                        className={clsx("w-full rounded border px-2 py-1 text-left",
                          session.presetRequest?.presetId === preset.id
                            ? "border-teal bg-teal/10 text-teal"
                            : "border-line text-muted hover:text-fg")}>
                        <span className="font-medium">{preset.name}</span>
                        <span className="ml-1 text-[9px] text-faint">
                          {preset.category} · {preset.scope}
                          {preset.template.channels.some((c) =>
                            c.keys.some((k) => k.interp === "bezier"))
                            ? " · advanced curve" : ""}</span>
                        <span className="mt-0.5 block text-[9px] text-faint">
                          {reasons[0]}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {session.presetRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-preset-plan">
                <p className="text-muted">
                  {session.presetRequest.label} — {`${
                    session.presetRequest.count}`} governed op
                  {session.presetRequest.count === 1 ? "" : "s"} pinned
                  at request time across {`${
                    session.presetRequest.count}`} clip
                  {session.presetRequest.count === 1 ? "" : "s"}</p>
                <button disabled={busy}
                  onClick={() => previewOpsList(
                    session.presetRequest!.ops as AnimOp[])}
                  className="mt-1.5 rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                  data-testid="assistant-preset-preview">
                  Preview this preset apply
                </button>
              </div>
            )}
            {/* AVEP-3-I2 — ordered spatial plan: create → bind →
                options commit as separate governed commands, strictly
                in order, each with its own preview → Apply. */}
            {session.spatialRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-spatial-plan">
                <p className="text-muted">
                  {session.spatialRequest.label}
                </p>
                <ol className="mt-1 space-y-0.5 text-muted">
                  {session.spatialRequest.stepLabels.map((l, i) => (
                    <li key={i}
                      data-testid={`assistant-spatial-step-${i}`}
                      className={i === session.spatialRequest!.stepIndex
                        ? "text-fg" : i < session.spatialRequest!.stepIndex
                          ? "text-faint line-through" : "text-faint"}>
                      {i + 1}. {l}
                      {i < session.spatialRequest!.stepIndex
                        ? " — committed" : ""}
                    </li>
                  ))}
                </ol>
                {session.spatialRequest.stepIndex <
                  session.spatialRequest.stepLabels.length ? (
                  <>
                    {clip && clip.id !== session.spatialRequest.clipId ? (
                      <p className="mt-1 text-amber-300"
                        data-testid="assistant-spatial-stale">
                        this plan was staged for clip{" "}
                        {session.spatialRequest.clipId} — the selected
                        clip changed; it is never retargeted silently.
                        Reselect that clip to continue, or cancel.
                      </p>
                    ) : (
                    <>
                    {spatialStepProposal && (
                      <div className="mt-1.5 rounded border border-amber/50 bg-amber/5 p-1.5"
                        data-testid="assistant-spatial-step-preview">
                        <p className="text-amber-200">
                          {spatialStepProposal.summary}
                        </p>
                        {(spatialStepProposal.warnings ?? [])
                          .map((w, i) => (
                            <p key={i} className="mt-0.5 text-amber-300">
                              {w}</p>
                          ))}
                      </div>
                    )}
                    <div className="mt-1.5 flex gap-1">
                      {spatialStepProposal ? (
                        <button disabled={busy}
                          onClick={applySpatialStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-spatial-step-apply">
                          Apply step {session.spatialRequest.stepIndex + 1}
                        </button>
                      ) : (
                        <button disabled={busy}
                          onClick={previewSpatialStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-spatial-step-preview-btn">
                          Preview step {
                            session.spatialRequest.stepIndex + 1} — {
                            session.spatialRequest.stepLabels[
                              session.spatialRequest.stepIndex]}
                        </button>
                      )}
                      {spatialStepProposal && (
                        <button disabled={busy}
                          onClick={() => setSpatialStepProposal(null)}
                          className="rounded border border-line px-2.5 py-1 text-muted">
                          Back
                        </button>
                      )}
                    </div>
                    </>
                    )}
                    <div className="mt-1 flex items-center gap-2">
                      <button disabled={busy}
                        onClick={cancelSpatialPlan}
                        className="rounded border border-line px-2 py-0.5
                          text-faint hover:text-red-300
                          disabled:opacity-40"
                        data-testid="assistant-spatial-cancel">
                        Cancel plan
                      </button>
                      {session.spatialRequest.stepIndex > 0 && (
                        <span className="text-faint"
                          data-testid="assistant-spatial-partial">
                          partial —{" "}
                          {session.spatialRequest.stepIndex} of{" "}
                          {session.spatialRequest.stepLabels.length}{" "}
                          steps committed
                        </span>
                      )}
                    </div>
                  </>
                ) : (
                  <p className="mt-1 text-teal"
                    data-testid="assistant-spatial-done">
                    plan complete — the binding is disabled (inert);
                    enable it in the Spatial panel when the motion is
                    right
                  </p>
                )}
              </div>
            )}
            {/* AVEP-3-I3 — ordered camera plan: create → ops → assign
                commit as separate governed commands, strictly in
                order, each with its own preview → Apply. */}
            {session.cameraRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-camera-plan">
                <p className="text-muted">
                  {session.cameraRequest.label}
                </p>
                <ol className="mt-1 space-y-0.5 text-muted">
                  {session.cameraRequest.stepLabels.map((l, i) => (
                    <li key={i}
                      data-testid={`assistant-camera-step-${i}`}
                      className={i === session.cameraRequest!.stepIndex
                        ? "text-fg" : i < session.cameraRequest!.stepIndex
                          ? "text-faint line-through" : "text-faint"}>
                      {i + 1}. {l}
                      {i < session.cameraRequest!.stepIndex
                        ? " — committed" : ""}
                    </li>
                  ))}
                </ol>
                {session.cameraRequest.stepIndex <
                  session.cameraRequest.stepLabels.length ? (
                  <>
                    {clip && session.cameraRequest.clipId &&
                      clip.id !== session.cameraRequest.clipId ? (
                      <p className="mt-1 text-amber-300"
                        data-testid="assistant-camera-stale">
                        this plan was staged for clip{" "}
                        {session.cameraRequest.clipId} — the selected
                        clip changed; it is never retargeted silently.
                        Reselect that clip to continue, or cancel.
                      </p>
                    ) : (
                    <>
                    {cameraStepProposal && (
                      <div className="mt-1.5 rounded border border-amber/50 bg-amber/5 p-1.5"
                        data-testid="assistant-camera-step-preview">
                        <p className="text-amber-200">
                          {cameraStepProposal.summary}
                        </p>
                        {(cameraStepProposal.warnings ?? [])
                          .map((w, i) => (
                            <p key={i} className="mt-0.5 text-amber-300">
                              {w}</p>
                          ))}
                      </div>
                    )}
                    <div className="mt-1.5 flex gap-1">
                      {cameraStepProposal ? (
                        <button disabled={busy}
                          onClick={applyCameraStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-camera-step-apply">
                          Apply step {session.cameraRequest.stepIndex + 1}
                        </button>
                      ) : (
                        <button disabled={busy}
                          onClick={previewCameraStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-camera-step-preview-btn">
                          Preview step {
                            session.cameraRequest.stepIndex + 1} — {
                            session.cameraRequest.stepLabels[
                              session.cameraRequest.stepIndex]}
                        </button>
                      )}
                      {cameraStepProposal && (
                        <button disabled={busy}
                          onClick={() => setCameraStepProposal(null)}
                          className="rounded border border-line px-2.5 py-1 text-muted">
                          Back
                        </button>
                      )}
                    </div>
                    </>
                    )}
                    <div className="mt-1 flex items-center gap-2">
                      <button disabled={busy}
                        onClick={cancelCameraPlan}
                        className="rounded border border-line px-2 py-0.5
                          text-faint hover:text-red-300
                          disabled:opacity-40"
                        data-testid="assistant-camera-cancel">
                        Cancel plan
                      </button>
                      {session.cameraRequest.stepIndex > 0 && (
                        <span className="text-faint"
                          data-testid="assistant-camera-partial">
                          partial —{" "}
                          {session.cameraRequest.stepIndex} of{" "}
                          {session.cameraRequest.stepLabels.length}{" "}
                          steps committed
                        </span>
                      )}
                    </div>
                  </>
                ) : (
                  <p className="mt-1 text-teal"
                    data-testid="assistant-camera-done">
                    plan complete — the camera is disabled (inert);
                    enable it in the Camera panel when the framing is
                    right — an enabled camera renders in export;
                    preview draws without applying it
                  </p>
                )}
              </div>
            )}
            {/* AVEP-3-I4 — ordered follow plan: create → ops commit
                as separate governed commands, strictly in order, each
                with its own preview → Apply. */}
            {session.followRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-follow-plan">
                <p className="text-muted">
                  {session.followRequest.label}
                </p>
                <ol className="mt-1 space-y-0.5 text-muted">
                  {session.followRequest.stepLabels.map((l, i) => (
                    <li key={i}
                      data-testid={`assistant-follow-step-${i}`}
                      className={i === session.followRequest!.stepIndex
                        ? "text-fg" : i < session.followRequest!.stepIndex
                          ? "text-faint line-through" : "text-faint"}>
                      {i + 1}. {l}
                      {i < session.followRequest!.stepIndex
                        ? " — committed" : ""}
                    </li>
                  ))}
                </ol>
                {session.followRequest.stepIndex <
                  session.followRequest.stepLabels.length ? (
                  <>
                    {clip &&
                      clip.id !== session.followRequest.clipId ? (
                      <p className="mt-1 text-amber-300"
                        data-testid="assistant-follow-stale">
                        this plan was staged for clip{" "}
                        {session.followRequest.clipId} — the selected
                        clip changed; it is never retargeted silently.
                        Reselect that clip to continue, or cancel.
                      </p>
                    ) : (
                    <>
                    {followStepProposal && (
                      <div className="mt-1.5 rounded border border-amber/50 bg-amber/5 p-1.5"
                        data-testid="assistant-follow-step-preview">
                        <p className="text-amber-200">
                          {followStepProposal.summary}
                        </p>
                        {(followStepProposal.warnings ?? [])
                          .map((w, i) => (
                            <p key={i} className="mt-0.5 text-amber-300">
                              {w}</p>
                          ))}
                      </div>
                    )}
                    <div className="mt-1.5 flex gap-1">
                      {followStepProposal ? (
                        <button disabled={busy}
                          onClick={applyFollowStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-follow-step-apply">
                          Apply step {session.followRequest.stepIndex + 1}
                        </button>
                      ) : (
                        <button disabled={busy}
                          onClick={previewFollowStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-follow-step-preview-btn">
                          Preview step {
                            session.followRequest.stepIndex + 1} — {
                            session.followRequest.stepLabels[
                              session.followRequest.stepIndex]}
                        </button>
                      )}
                      {followStepProposal && (
                        <button disabled={busy}
                          onClick={() => setFollowStepProposal(null)}
                          className="rounded border border-line px-2.5 py-1 text-muted">
                          Back
                        </button>
                      )}
                    </div>
                    </>
                    )}
                    <div className="mt-1 flex items-center gap-2">
                      <button disabled={busy}
                        onClick={cancelFollowPlan}
                        className="rounded border border-line px-2 py-0.5
                          text-faint hover:text-red-300
                          disabled:opacity-40"
                        data-testid="assistant-follow-cancel">
                        Cancel plan
                      </button>
                      {session.followRequest.stepIndex > 0 && (
                        <span className="text-faint"
                          data-testid="assistant-follow-partial">
                          partial —{" "}
                          {session.followRequest.stepIndex} of{" "}
                          {session.followRequest.stepLabels.length}{" "}
                          steps committed
                        </span>
                      )}
                    </div>
                  </>
                ) : (
                  <p className="mt-1 text-teal"
                    data-testid="assistant-follow-done">
                    plan complete — an enabled follow on an enabled
                    camera renders in export; preview draws without
                    applying it
                  </p>
                )}
              </div>
            )}
            {/* AVEP-4-I3 — ordered tracking-camera plan: create → ops
                commit as separate governed commands, strictly in
                order, each with its own preview → Apply. The binding
                id resolves after create commits (1:1 per camera). */}
            {session.trackCamRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-trackcam-plan">
                <p className="text-muted">
                  {session.trackCamRequest.label}
                </p>
                <ol className="mt-1 space-y-0.5 text-muted">
                  {session.trackCamRequest.stepLabels.map((l, i) => (
                    <li key={i}
                      data-testid={`assistant-trackcam-step-${i}`}
                      className={i === session.trackCamRequest!.stepIndex
                        ? "text-fg" : i < session.trackCamRequest!.stepIndex
                          ? "text-faint line-through" : "text-faint"}>
                      {i + 1}. {l}
                      {i < session.trackCamRequest!.stepIndex
                        ? " — committed" : ""}
                    </li>
                  ))}
                </ol>
                {session.trackCamRequest.stepIndex <
                  session.trackCamRequest.stepLabels.length ? (
                  <>
                    {clip &&
                      clip.id !== session.trackCamRequest.clipId ? (
                      <p className="mt-1 text-amber-300"
                        data-testid="assistant-trackcam-stale">
                        this plan was staged for clip{" "}
                        {session.trackCamRequest.clipId} — the selected
                        clip changed; it is never retargeted silently.
                        Reselect that clip to continue, or cancel.
                      </p>
                    ) : (
                    <>
                    {trackCamStepProposal && (
                      <div className="mt-1.5 rounded border border-amber/50 bg-amber/5 p-1.5"
                        data-testid="assistant-trackcam-step-preview">
                        <p className="text-amber-200">
                          {trackCamStepProposal.summary}
                        </p>
                        {(trackCamStepProposal.warnings ?? [])
                          .map((w, i) => (
                            <p key={i} className="mt-0.5 text-amber-300">
                              {w}</p>
                          ))}
                      </div>
                    )}
                    <div className="mt-1.5 flex gap-1">
                      {trackCamStepProposal ? (
                        <button disabled={busy}
                          onClick={applyTrackCamStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-trackcam-step-apply">
                          Apply step {session.trackCamRequest.stepIndex + 1}
                        </button>
                      ) : (
                        <button disabled={busy}
                          onClick={previewTrackCamStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-trackcam-step-preview-btn">
                          Preview step {
                            session.trackCamRequest.stepIndex + 1} — {
                            session.trackCamRequest.stepLabels[
                              session.trackCamRequest.stepIndex]}
                        </button>
                      )}
                      {trackCamStepProposal && (
                        <button disabled={busy}
                          onClick={() => setTrackCamStepProposal(null)}
                          className="rounded border border-line px-2.5 py-1 text-muted">
                          Back
                        </button>
                      )}
                    </div>
                    </>
                    )}
                    <div className="mt-1 flex items-center gap-2">
                      <button disabled={busy}
                        onClick={cancelTrackCamPlan}
                        className="rounded border border-line px-2 py-0.5
                          text-faint hover:text-red-300
                          disabled:opacity-40"
                        data-testid="assistant-trackcam-cancel">
                        Cancel plan
                      </button>
                      {session.trackCamRequest.stepIndex > 0 && (
                        <span className="text-faint"
                          data-testid="assistant-trackcam-partial">
                          partial —{" "}
                          {session.trackCamRequest.stepIndex} of{" "}
                          {session.trackCamRequest.stepLabels.length}{" "}
                          steps committed
                        </span>
                      )}
                    </div>
                  </>
                ) : (
                  <p className="mt-1 text-teal"
                    data-testid="assistant-trackcam-done">
                    plan complete — an enabled binding on an enabled
                    camera renders in export; preview draws without
                    applying it
                  </p>
                )}
              </div>
            )}
            {/* AVEP-4-I4 — ordered tracking-workspace plan: governed
                steps preview → commit in order; presentation steps
                (navigate / review filter / explain) apply directly
                as disclosed workspace actions. */}
            {session.trackingWsRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-trackws-plan">
                <p className="text-muted">
                  {session.trackingWsRequest.label}
                </p>
                <ol className="mt-1 space-y-0.5 text-muted">
                  {session.trackingWsRequest.steps.map((s, i) => (
                    <li key={i}
                      data-testid={`assistant-trackws-step-${i}`}
                      className={i === session.trackingWsRequest!.stepIndex
                        ? "text-fg" : i < session.trackingWsRequest!.stepIndex
                          ? "text-faint line-through" : "text-faint"}>
                      {i + 1}. {s.label}
                      {s.command === null ? " (view)" : ""}
                      {i < session.trackingWsRequest!.stepIndex
                        ? " — applied" : ""}
                    </li>
                  ))}
                </ol>
                {session.trackingWsRequest.stepIndex <
                  session.trackingWsRequest.steps.length ? (
                  <>
                    {clip &&
                      clip.id !== session.trackingWsRequest.clipId ? (
                      <p className="mt-1 text-amber-300"
                        data-testid="assistant-trackws-stale">
                        this plan was staged for clip{" "}
                        {session.trackingWsRequest.clipId} — the selected
                        clip changed; it is never retargeted silently.
                        Reselect that clip to continue, or cancel.
                      </p>
                    ) : (
                    <>
                    {trackWsStepProposal && (
                      <div className="mt-1.5 rounded border border-amber/50 bg-amber/5 p-1.5"
                        data-testid="assistant-trackws-step-preview">
                        <p className="text-amber-200">
                          {trackWsStepProposal.summary}
                        </p>
                        {(trackWsStepProposal.warnings ?? [])
                          .map((w, i) => (
                            <p key={i} className="mt-0.5 text-amber-300">
                              {w}</p>
                          ))}
                      </div>
                    )}
                    <div className="mt-1.5 flex gap-1">
                      {session.trackingWsRequest.steps[
                        session.trackingWsRequest.stepIndex]
                        .command === null ? (
                        <button disabled={busy}
                          onClick={execTrackWsPresentation}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-trackws-step-apply">
                          Apply step {session.trackingWsRequest.stepIndex + 1}
                        </button>
                      ) : trackWsStepProposal ? (
                        <button disabled={busy}
                          onClick={applyTrackWsStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-trackws-step-apply">
                          Apply step {session.trackingWsRequest.stepIndex + 1}
                        </button>
                      ) : (
                        <button disabled={busy}
                          onClick={previewTrackWsStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-trackws-step-preview-btn">
                          Preview step {
                            session.trackingWsRequest.stepIndex + 1} — {
                            session.trackingWsRequest.steps[
                              session.trackingWsRequest.stepIndex].label}
                        </button>
                      )}
                      {trackWsStepProposal && (
                        <button disabled={busy}
                          onClick={() => setTrackWsStepProposal(null)}
                          className="rounded border border-line px-2.5 py-1 text-muted">
                          Back
                        </button>
                      )}
                    </div>
                    </>
                    )}
                    <div className="mt-1 flex items-center gap-2">
                      <button disabled={busy}
                        onClick={cancelTrackWsPlan}
                        className="rounded border border-line px-2 py-0.5
                          text-faint hover:text-red-300
                          disabled:opacity-40"
                        data-testid="assistant-trackws-cancel">
                        Cancel plan
                      </button>
                      {session.trackingWsRequest.stepIndex > 0 && (
                        <span className="text-faint"
                          data-testid="assistant-trackws-partial">
                          partial —{" "}
                          {session.trackingWsRequest.stepIndex} of{" "}
                          {session.trackingWsRequest.steps.length}{" "}
                          steps applied
                        </span>
                      )}
                    </div>
                  </>
                ) : (
                  <p className="mt-1 text-teal"
                    data-testid="assistant-trackws-done">
                    plan complete — governed steps committed through
                    preview; view steps applied as disclosed actions
                  </p>
                )}
              </div>
            )}
            {/* AVEP-4-I5 — ordered compositing plan: governed
                timeline.composite.* / anim.batch steps preview →
                commit in order; presentation steps (navigate /
                explain) apply directly as disclosed workspace
                actions. */}
            {session.compositeRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-composite-plan">
                <p className="text-muted">
                  {session.compositeRequest.label}
                </p>
                <ol className="mt-1 space-y-0.5 text-muted">
                  {session.compositeRequest.steps.map((s, i) => (
                    <li key={i}
                      data-testid={`assistant-composite-step-${i}`}
                      className={i === session.compositeRequest!.stepIndex
                        ? "text-fg" : i < session.compositeRequest!.stepIndex
                          ? "text-faint line-through" : "text-faint"}>
                      {i + 1}. {s.label}
                      {s.command === null ? " (view)" : ""}
                      {i < session.compositeRequest!.stepIndex
                        ? " — applied" : ""}
                    </li>
                  ))}
                </ol>
                {session.compositeRequest.stepIndex <
                  session.compositeRequest.steps.length ? (
                  <>
                    {clip &&
                      clip.id !== session.compositeRequest.clipId ? (
                      <p className="mt-1 text-amber-300"
                        data-testid="assistant-composite-stale">
                        this plan was staged for clip{" "}
                        {session.compositeRequest.clipId} — the selected
                        clip changed; it is never retargeted silently.
                        Reselect that clip to continue, or cancel.
                      </p>
                    ) : (
                    <>
                    {compositeStepProposal && (
                      <div className="mt-1.5 rounded border border-amber/50 bg-amber/5 p-1.5"
                        data-testid="assistant-composite-step-preview">
                        <p className="text-amber-200">
                          {compositeStepProposal.summary}
                        </p>
                        {(compositeStepProposal.warnings ?? [])
                          .map((w, i) => (
                            <p key={i} className="mt-0.5 text-amber-300">
                              {w}</p>
                          ))}
                      </div>
                    )}
                    <div className="mt-1.5 flex gap-1">
                      {session.compositeRequest.steps[
                        session.compositeRequest.stepIndex]
                        .command === null ? (
                        <button disabled={busy}
                          onClick={execCompositePresentation}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-composite-step-apply">
                          Apply step {session.compositeRequest.stepIndex + 1}
                        </button>
                      ) : compositeStepProposal ? (
                        <button disabled={busy}
                          onClick={applyCompositeStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-composite-step-apply">
                          Apply step {session.compositeRequest.stepIndex + 1}
                        </button>
                      ) : (
                        <button disabled={busy}
                          onClick={previewCompositeStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-composite-step-preview-btn">
                          Preview step {
                            session.compositeRequest.stepIndex + 1} — {
                            session.compositeRequest.steps[
                              session.compositeRequest.stepIndex].label}
                        </button>
                      )}
                      {compositeStepProposal && (
                        <button disabled={busy}
                          onClick={() => setCompositeStepProposal(null)}
                          className="rounded border border-line px-2.5 py-1 text-muted">
                          Back
                        </button>
                      )}
                    </div>
                    </>
                    )}
                    <div className="mt-1 flex items-center gap-2">
                      <button disabled={busy}
                        onClick={cancelCompositePlan}
                        className="rounded border border-line px-2 py-0.5
                          text-faint hover:text-red-300
                          disabled:opacity-40"
                        data-testid="assistant-composite-cancel">
                        Cancel plan
                      </button>
                      {session.compositeRequest.stepIndex > 0 && (
                        <span className="text-faint"
                          data-testid="assistant-composite-partial">
                          partial —{" "}
                          {session.compositeRequest.stepIndex} of{" "}
                          {session.compositeRequest.steps.length}{" "}
                          steps applied
                        </span>
                      )}
                    </div>
                  </>
                ) : (
                  <p className="mt-1 text-teal"
                    data-testid="assistant-composite-done">
                    plan complete — governed steps committed through
                    preview; view steps applied as disclosed actions
                  </p>
                )}
              </div>
            )}
            {/* AVEP-4-I1 — ordered tracking plan: create → ops →
                run/retrack commit as separate governed commands,
                strictly in order, each with its own preview → Apply.
                The run step queues a job only — the proposal applies
                from the Tracking panel, never auto-committed. */}
            {session.trackRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-track-plan">
                <p className="text-muted">
                  {session.trackRequest.label}
                </p>
                <ol className="mt-1 space-y-0.5 text-muted">
                  {session.trackRequest.stepLabels.map((l, i) => (
                    <li key={i}
                      data-testid={`assistant-track-step-${i}`}
                      className={i === session.trackRequest!.stepIndex
                        ? "text-fg" : i < session.trackRequest!.stepIndex
                          ? "text-faint line-through" : "text-faint"}>
                      {i + 1}. {l}
                      {i < session.trackRequest!.stepIndex
                        ? " — committed" : ""}
                    </li>
                  ))}
                </ol>
                {session.trackRequest.stepIndex <
                  session.trackRequest.stepLabels.length ? (
                  <>
                    {clip &&
                      clip.id !== session.trackRequest.clipId ? (
                      <p className="mt-1 text-amber-300"
                        data-testid="assistant-track-stale">
                        this plan was staged for clip{" "}
                        {session.trackRequest.clipId} — the selected
                        clip changed; it is never retargeted silently.
                        Reselect that clip to continue, or cancel.
                      </p>
                    ) : (
                    <>
                    {trackStepProposal && (
                      <div className="mt-1.5 rounded border border-amber/50 bg-amber/5 p-1.5"
                        data-testid="assistant-track-step-preview">
                        <p className="text-amber-200">
                          {trackStepProposal.summary}
                        </p>
                        {(trackStepProposal.warnings ?? [])
                          .map((w, i) => (
                            <p key={i} className="mt-0.5 text-amber-300">
                              {w}</p>
                          ))}
                      </div>
                    )}
                    <div className="mt-1.5 flex gap-1">
                      {trackStepProposal ? (
                        <button disabled={busy}
                          onClick={applyTrackStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-track-step-apply">
                          Apply step {session.trackRequest.stepIndex + 1}
                        </button>
                      ) : (
                        <button disabled={busy}
                          onClick={previewTrackStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-track-step-preview-btn">
                          Preview step {
                            session.trackRequest.stepIndex + 1} — {
                            session.trackRequest.stepLabels[
                              session.trackRequest.stepIndex]}
                        </button>
                      )}
                      {trackStepProposal && (
                        <button disabled={busy}
                          onClick={() => setTrackStepProposal(null)}
                          className="rounded border border-line px-2.5 py-1 text-muted">
                          Back
                        </button>
                      )}
                    </div>
                    </>
                    )}
                    <div className="mt-1 flex items-center gap-2">
                      <button disabled={busy}
                        onClick={cancelTrackPlan}
                        className="rounded border border-line px-2 py-0.5
                          text-faint hover:text-red-300
                          disabled:opacity-40"
                        data-testid="assistant-track-cancel">
                        Cancel plan
                      </button>
                      {session.trackRequest.stepIndex > 0 && (
                        <span className="text-faint"
                          data-testid="assistant-track-partial">
                          partial —{" "}
                          {session.trackRequest.stepIndex} of{" "}
                          {session.trackRequest.stepLabels.length}{" "}
                          steps committed
                        </span>
                      )}
                    </div>
                  </>
                ) : (
                  <p className="mt-1 text-teal"
                    data-testid="assistant-track-done">
                    plan complete — the track's state is governed;
                    engine rows only become durable when its proposal
                    is applied in the Tracking panel
                  </p>
                )}
              </div>
            )}
            {/* AVEP-4-I2 — ordered masking plan: create → ops →
                reorder → duplicate → delete as separate governed
                commands, strictly in order, each with its own
                preview → Apply. */}
            {session.maskRequest && (
              <div className="mt-2 rounded border border-line/60 bg-panel/50 p-2"
                data-testid="assistant-mask-plan">
                <p className="text-muted">
                  {session.maskRequest.label}
                </p>
                <ol className="mt-1 space-y-0.5 text-muted">
                  {session.maskRequest.stepLabels.map((l, i) => (
                    <li key={i}
                      data-testid={`assistant-mask-step-${i}`}
                      className={i === session.maskRequest!.stepIndex
                        ? "text-fg" : i < session.maskRequest!.stepIndex
                          ? "text-faint line-through" : "text-faint"}>
                      {i + 1}. {l}
                      {i < session.maskRequest!.stepIndex
                        ? " — committed" : ""}
                    </li>
                  ))}
                </ol>
                {session.maskRequest.stepIndex <
                  session.maskRequest.stepLabels.length ? (
                  <>
                    {clip &&
                      clip.id !== session.maskRequest.clipId ? (
                      <p className="mt-1 text-amber-300"
                        data-testid="assistant-mask-stale">
                        this plan was staged for clip{" "}
                        {session.maskRequest.clipId} — the selected
                        clip changed; it is never retargeted silently.
                        Reselect that clip to continue, or cancel.
                      </p>
                    ) : (
                    <>
                    {maskStepProposal && (
                      <div className="mt-1.5 rounded border border-amber/50 bg-amber/5 p-1.5"
                        data-testid="assistant-mask-step-preview">
                        <p className="text-amber-200">
                          {maskStepProposal.summary}
                        </p>
                        {(maskStepProposal.warnings ?? [])
                          .map((w, i) => (
                            <p key={i} className="mt-0.5 text-amber-300">
                              {w}</p>
                          ))}
                      </div>
                    )}
                    <div className="mt-1.5 flex gap-1">
                      {maskStepProposal ? (
                        <button disabled={busy}
                          onClick={applyMaskStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-mask-step-apply">
                          Apply step {session.maskRequest.stepIndex + 1}
                        </button>
                      ) : (
                        <button disabled={busy}
                          onClick={previewMaskStep}
                          className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                          data-testid="assistant-mask-step-preview-btn">
                          Preview step {
                            session.maskRequest.stepIndex + 1} — {
                            session.maskRequest.stepLabels[
                              session.maskRequest.stepIndex]}
                        </button>
                      )}
                      {maskStepProposal && (
                        <button disabled={busy}
                          onClick={() => setMaskStepProposal(null)}
                          className="rounded border border-line px-2.5 py-1 text-muted">
                          Back
                        </button>
                      )}
                    </div>
                    </>
                    )}
                    <div className="mt-1 flex items-center gap-2">
                      <button disabled={busy}
                        onClick={cancelMaskPlan}
                        className="rounded border border-line px-2 py-0.5
                          text-faint hover:text-red-300
                          disabled:opacity-40"
                        data-testid="assistant-mask-cancel">
                        Cancel plan
                      </button>
                      {session.maskRequest.stepIndex > 0 && (
                        <span className="text-faint"
                          data-testid="assistant-mask-partial">
                          partial —{" "}
                          {session.maskRequest.stepIndex} of{" "}
                          {session.maskRequest.stepLabels.length}{" "}
                          steps committed
                        </span>
                      )}
                    </div>
                  </>
                ) : (
                  <p className="mt-1 text-teal"
                    data-testid="assistant-mask-done">
                    plan complete — enabled masks on the clip's stack
                    render in export; review them in the Masking panel
                  </p>
                )}
              </div>
            )}
          </section>
        )}

        {/* AVEP-P4 — rendered-preview request: one governed command
            pinned at interpret time; previews + commits only on
            explicit Apply. Timeline-scoped — usable without a clip. */}
        {session.previewRequest && detail && (
          <section className="rounded border border-line bg-card p-2"
            data-testid="assistant-preview-request">
            <h3 className="text-[10px] font-semibold uppercase text-faint">
              Rendered preview
            </h3>
            <p className="mt-1 text-muted"
              data-testid="assistant-preview-label">
              {session.previewRequest.label}
            </p>
            {detail.id !== session.previewRequest.timelineId ? (
              <p className="mt-1 text-amber-300"
                data-testid="assistant-preview-stale">
                this request was staged for timeline{" "}
                {session.previewRequest.timelineId} — the selected
                timeline changed; it is never retargeted silently.
                Reselect it to continue, or cancel.
              </p>
            ) : session.previewRequest.coverage ? (
              <>
                {/* P-5 — coverage explanation: read the live canonical
                 * map; the answer names the decided source and why.
                 * Informational — no governed command, no approval. */}
                <div className="mt-1.5 rounded border border-line bg-black/20 p-1.5"
                  data-testid="assistant-preview-coverage">
                  {coverageExplain().map((line, i) => (
                    <p key={i} className="text-muted">{line}</p>
                  ))}
                </div>
                <div className="mt-1.5 flex gap-1">
                  <button disabled={busy}
                    onClick={cancelPreviewPlan}
                    className="rounded border border-line px-2.5 py-1
                      text-faint hover:text-red-300 disabled:opacity-40"
                    data-testid="assistant-preview-cancel">
                    Dismiss
                  </button>
                </div>
              </>
            ) : !session.previewRequest.command ? (
              <>
                {/* P-5 — presentation-only plan: the Apply applies the
                 * mode (+ named quality) to the shared preview store;
                 * nothing is previewed/committed because nothing
                 * mutates timeline state. */}
                <div className="mt-1.5 flex gap-1">
                  <button disabled={busy}
                    onClick={applyPreviewMode}
                    className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                    data-testid="assistant-preview-apply">
                    Apply — set preview selection
                  </button>
                  <button disabled={busy}
                    onClick={cancelPreviewPlan}
                    className="rounded border border-line px-2.5 py-1
                      text-faint hover:text-red-300 disabled:opacity-40"
                    data-testid="assistant-preview-cancel">
                    Cancel
                  </button>
                </div>
                <p className="mt-1 text-[9px] text-faint">
                  changes the preview source preference only — the
                  timeline, proxies and segments are untouched
                </p>
              </>
            ) : (
              <>
                {previewStepProposal && (
                  <div className="mt-1.5 rounded border border-amber/50 bg-amber/5 p-1.5"
                    data-testid="assistant-preview-step-preview">
                    <p className="text-amber-200">
                      {previewStepProposal.summary}
                    </p>
                    {(previewStepProposal.warnings ?? []).map((w, i) => (
                      <p key={i} className="mt-0.5 text-amber-300">
                        {w}</p>
                    ))}
                  </div>
                )}
                <div className="mt-1.5 flex gap-1">
                  {previewStepProposal ? (
                    <button disabled={busy}
                      onClick={applyPreviewStep}
                      className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                      data-testid="assistant-preview-apply">
                      Apply — {
                        session.previewRequest.command ===
                          "timeline.preview.clear"
                          ? "clear segments" : "queue the render"}
                    </button>
                  ) : (
                    <button disabled={busy}
                      onClick={previewPreviewStep}
                      className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40"
                      data-testid="assistant-preview-preview-btn">
                      Preview request
                    </button>
                  )}
                  {previewStepProposal && (
                    <button disabled={busy}
                      onClick={() => setPreviewStepProposal(null)}
                      className="rounded border border-line px-2.5 py-1 text-muted">
                      Back
                    </button>
                  )}
                  <button disabled={busy}
                    onClick={cancelPreviewPlan}
                    className="rounded border border-line px-2.5 py-1
                      text-faint hover:text-red-300 disabled:opacity-40"
                    data-testid="assistant-preview-cancel">
                    Cancel
                  </button>
                </div>
                {session.previewRequest.command ===
                  "timeline.preview.render" && (
                  <p className="mt-1 text-[9px] text-faint">
                    renders decoded frames for the interval at the
                    chosen quality — approval enqueues one preview-lane
                    job; coverage lands under rendered mode in the
                    Preview panel
                  </p>
                )}
              </>
            )}
          </section>
        )}

        {/* prompt overrides — timeline-scoped: preview requests need
            no clip; animation requests still resolve against one. */}
        {(clip || detail) && (
          <section className="rounded border border-line bg-card p-2"
            data-testid="assistant-prompt">
            <h3 className="text-[10px] font-semibold uppercase text-faint">
              Adjust with words
            </h3>
            <p className="mt-0.5 text-[9px] text-faint">
              Supported: “last 3 seconds” · “15% zoom” · “from the
              right” · “use linear” · “rotate 5 degrees” · “replace
              existing keys” · presets: “use a cinematic push-in over
              two seconds, increase scale by 15%, preserve existing
              rotation” · rendered preview: “render preview”,
              “render preview high”, “render preview — next 2
              seconds”, “clear preview cache”. A prompt is a request,
              never an approval.
            </p>
            <div className="mt-1.5 flex gap-1">
              <input value={session.prompt}
                onChange={(e) => patchSession({ prompt: e.target.value })}
                onKeyDown={(e) => { if (e.key === "Enter") interpret(); }}
                aria-label="Assistant prompt"
                placeholder='e.g. "fade in over 2 seconds"'
                className="min-w-0 flex-1 rounded border border-line bg-panel px-2 py-1" />
              <button onClick={interpret}
                className="rounded border border-line px-2 py-1 text-muted hover:text-fg">
                Interpret
              </button>
            </div>
            {parsed && (
              <div className="mt-1.5 text-[10px]" data-testid="assistant-parse">
                {parsed.understood.map((u, i) => (
                  <p key={i} className="text-teal">✓ {u}</p>
                ))}
                {parsed.issues.map((u, i) => (
                  <p key={i} className="text-amber-300">⚠ {u}</p>
                ))}
              </div>
            )}
          </section>
        )}

        {/* staged proposal — approval applies the pinned preview */}
        {pending && (
          <section className="rounded border border-amber/50 bg-amber/5 p-2"
            data-testid="assistant-pending">
            <h3 className="font-semibold text-amber-200">
              Review — {pending.proposal.summary}
            </h3>
            {pending.workspace !== "assistant" && (
              <p className="mt-0.5 text-[10px] text-faint">
                Staged in {WORKSPACE_LABEL[pending.workspace] ??
                  pending.workspace} — shared proposal; approval
                applies the same pinned preview.
              </p>
            )}
            {drifted && (
              <p className="mt-1 text-[10px] text-amber-300">
                The staged request changed since this preview —
                preview again before applying.
              </p>
            )}
            {stale && (
              <p className="mt-1 text-[10px] text-amber-300">
                The timeline changed since this preview — a fresh
                preview is required before approval.
              </p>
            )}
            {(() => {
              /* I2-QM (R03) — a moved graph selection cannot redirect
               * the pinned ops; disclose the divergence honestly. */
              const stagedKeys = new Set(pending.ops
                .map((o) => String(o.key_id ?? ""))
                .filter((k) => k && k !== "null" && k !== "undefined"));
              return gctx && stagedKeys.size > 0 &&
                  !stagedKeys.has(gctx.key.id) ? (
                <p className="mt-1 text-[10px] text-amber-300"
                  data-testid="assistant-pending-diverged">
                  the graph selection moved to key {gctx.key.id} — this
                  proposal stays pinned to its staged keys
                </p>
              ) : null;
            })()}
            <ul className="mt-1 space-y-0.5 text-muted">
              {(pending.proposal.resolved_anim?.operations ?? [])
                .map((eff, i) => (
                  <li key={i}>
                    {describeEffect(eff)}
                    {eff.note
                      ? <span className="text-faint"> — {eff.note}</span>
                      : ""}
                  </li>
                ))}
            </ul>
            {pending.proposal.warnings.map((w, i) => (
              <p key={i} className="mt-1 text-amber-300">{w}</p>
            ))}
            <div className="mt-2 flex gap-1">
              {stale || drifted ? (
                <button disabled={busy} onClick={rePreview}
                  className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40">
                  Preview again
                </button>
              ) : (
                <button disabled={busy} onClick={applyPending}
                  className="rounded bg-action px-2.5 py-1 text-ink disabled:opacity-40">
                  Apply
                </button>
              )}
              <button disabled={busy}
                onClick={() => useApp.getState().setPendingEdit(null)}
                className="rounded border border-line px-2.5 py-1 text-muted">
                Discard
              </button>
            </div>
          </section>
        )}

        <p className="px-1 text-[9px] leading-snug text-faint">
          Honest scope: this assistant is deterministic and local —
          recipe rules plus a bounded phrase grammar. It cannot render
          previews, call external models, hold unrestricted
          conversations, or act on its own. Suggestions are not
          instructions; every change needs your explicit Apply.
        </p>
      </div>
    </aside>
  );
}
