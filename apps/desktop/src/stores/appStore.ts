import { create } from "zustand";
import { apiFetch } from "../api/client";
import type {
  AdapterProfile,
  AssetPage,
  BackupRun,
  CommandProposal,
  Entity,
  EntityAssetLink,
  EntityRevision,
  GpuSchedulerState,
  HardwareReport,
  Job,
  ModelArtifact,
  ModelCatalogEntry,
  Project,
  ProjectCard,
  StorageLocation,
  StoryboardScene,
} from "../api/types";

const TERMINAL_STATUSES = new Set<Job["status"]>(["succeeded", "failed", "cancelled"]);

/** Asset browser page size — bounded so arbitrarily large projects never
 * load their full asset set into the UI at once (issue #266). */
const ASSETS_PAGE_SIZE = 200;
/** Monotonic request id for refreshAssets stale-response discards. */
let assetsReqSeq = 0;

function jobRank(status: string): number {
  return TERMINAL_STATUSES.has(status as Job["status"]) ? 2
    : status === "running" ? 1 : 0;
}

/** U-2b-1 R1 — freshness merge for an authoritative (HTTP) job row
 * against a possibly newer WS-derived entry. Monotonic per job:
 * queued < running < terminal; equal rank → higher progress wins.
 * cancel_requested is sticky — an older snapshot may not un-ask. */
export function mergeJobEntry(existing: Job | undefined, incoming: Job): Job {
  if (!existing) return incoming;
  const ri = jobRank(incoming.status), re = jobRank(existing.status);
  if (ri < re) return existing;
  if (ri === re && incoming.progress < existing.progress) return existing;
  return {
    ...incoming,
    cancel_requested:
      Boolean(incoming.cancel_requested) || Boolean(existing.cancel_requested),
  };
}

/** App-level ops jobs (imports, downloads, benchmarks) carry
 * project_id === null — they are global and survive project switches. */
function keepAppLevel(jobs: Record<string, Job>): Record<string, Job> {
  return Object.fromEntries(
    Object.entries(jobs).filter(([, j]) => j.project_id === null));
}

export type Page = "home" | "projects" | "models" | "providers" | "project";
export type WorkspaceTab =
  | "first_film" | "overview" | "screenplay" | "storyboard" | "timeline" | "cast" | "worlds" | "locations"
  | "generate" | "cloud" | "assets" | "backups" | "settings"
  | "guided_edit" | "animation" | "tracking" | "compositing";
export type WorkspaceMode = "guided" | "standard" | "advanced";

/** I4-Q — a previewed governed animation edit awaiting approval,
 * preserved across workspace switches. `ops` are the normalized staged
 * ops (AnimOp shapes); the proposal is the planner's verbatim effect
 * set — approval applies exactly this, never a re-derived payload. */
export interface PendingEditProposal {
  workspace: string;
  ops: Record<string, unknown>[];
  proposal: CommandProposal;
  timelineId: string;
  timelineRevision: number;
}

/** AVEP-4-I4 — a previewed governed tracking-domain mutation
 * awaiting approval. Separate envelope from pendingEdit: tracking
 * commands (track, mask, trackcamera families) never flow through
 * the anim-op apply path, and an anim proposal never applies
 * here. */
export interface PendingTrackingProposal {
  workspace: "tracking";
  label: string;
  command: string;
  payload: Record<string, unknown>;
  proposal: CommandProposal;
  timelineId: string;
  clipId: string;
}

/** AVEP-4-I5 — a previewed governed compositing mutation awaiting
 * approval. timeline.composite.* commands never flow through the
 * anim-op apply path; the envelope carries the command + payload so
 * approval applies exactly what the planner previewed. */
export interface PendingCompositeProposal {
  workspace: "compositing";
  label: string;
  command: string;
  payload: Record<string, unknown>;
  proposal: CommandProposal;
  timelineId: string;
  clipId: string;
}

/** AVEP-4-I4 — presentation-only review filter the workspace and
 * assistant share (never authoritative, never mutates state). */
export interface TrackingWsFilter {
  state: string | null;
  enabledOnly: boolean;
  belowConfidence: number | null;
}

/** I5 — per-timeline assistant session. Kept keyed by timeline so the
 * panel's recommendation/override context survives workspace switches
 * while remaining isolated between timelines; cleared wholesale on a
 * project switch (no cross-project leakage). Session-level continuity
 * only — no new persistence. */
export interface AssistantSession {
  recipeId: string | null;
  prompt: string;
  overrides: Record<string, unknown>;
  /** canonical JSON fingerprint of the ops a staged proposal was
   * previewed from — changing recipe/overrides invalidates it. */
  stagedOpsJson: string | null;
  /** I2-QM (R03) — resolved graph-context request: the bounded
   * governed ops the assistant produced from the published graph
   * selection, PINNED at interpret time. A later selection change
   * cannot redirect it; divergence is disclosed, never silently
   * retargeted. */
  graphRequest: {
    label: string;
    ops: Record<string, unknown>[];
    target: { channelId: string; keyId: string; param: string };
    count: number;
  } | null;
  /** AVEP-2-I4 — resolved preset request: the pinned governed
   * anim.preset_apply ops the assistant produced from a preset
   * recommendation or a bounded preset-addressed prompt — pinned at
   * interpret time, staged through the same preview → approval →
   * commit envelope as every other proposal. */
  presetRequest: {
    label: string;
    ops: Record<string, unknown>[];
    presetId: string;
    count: number;
  } | null;
  /** AVEP-3-I2 — resolved spatial-motion request: the ORDERED plan of
   * governed spatial commands produced by the bounded spatial
   * grammar — each step previews + commits separately, strictly in
   * order; the bind step's path id resolves after create commits. */
  spatialRequest: {
    label: string;
    geometry: Record<string, unknown>;
    /** timeline.spatial.update ops for the final step. */
    ops: Record<string, unknown>[];
    stepLabels: string[];
    /** index of the next uncommitted step (0..stepLabels.length). */
    stepIndex: number;
    /** path id produced by the create step. */
    createdPathId: string | null;
    /** I2-QM (R03) — the clip the recipe was planned for. A later clip
     * switch never retargets the plan: the panel discloses staleness
     * and refuses to preview/commit until the clip is reselected. */
    clipId: string;
  } | null;
  /** AVEP-3-I3 — resolved camera request: the ORDERED plan of
   * governed camera commands produced by the bounded camera grammar —
   * each step previews + commits separately, strictly in order; the
   * ops/assign steps' camera id resolves after create commits. */
  cameraRequest: {
    label: string;
    /** staged camera.ops ops for the camera.ops step. */
    ops: Record<string, unknown>[];
    /** assignment scope for the final step (null = none). */
    assign: "shot" | "fallback" | null;
    stepLabels: string[];
    /** governed command per step — parallels stepLabels exactly. */
    stepCommands: string[];
    /** index of the next uncommitted step (0..stepLabels.length). */
    stepIndex: number;
    /** camera id produced by the create step (null = existing target). */
    createdCameraId: string | null;
    /** existing camera targeted by ops/assign (no create step). */
    targetCameraId: string | null;
    /** name carried by the create step (resolves createdCameraId). */
    newCameraName: string | null;
    /** the clip/shot context the plan was pinned to. */
    clipId: string | null;
    shotId: string | null;
  } | null;
  /** AVEP-3-I4 — resolved camera-follow request: the ORDERED plan of
   * governed camerafollow.* commands produced by the bounded follow
   * grammar — each step previews + commits separately, strictly in
   * order; the ops step's follow id resolves after create commits. */
  followRequest: {
    label: string;
    /** staged fol.* ops for the camerafollow.ops step. */
    ops: Record<string, unknown>[];
    stepLabels: string[];
    /** governed command per step — parallels stepLabels exactly. */
    stepCommands: string[];
    /** index of the next uncommitted step (0..stepLabels.length). */
    stepIndex: number;
    /** camera the follow binds to (resolved at interpret time). */
    targetCameraId: string;
    /** follow id produced by the create step (null = existing row,
     * resolved from the follow library by camera_id). */
    createdFollowId: string | null;
    /** the clip context the plan was pinned to (the follow target). */
    clipId: string;
  } | null;
  /** AVEP-4-I1 — resolved tracking request: the ORDERED plan of
   * governed track.* commands produced by the bounded track
   * grammar — create → ops → run/retrack, each step previewing +
   * committing separately, strictly in order; the ops/run steps'
   * track id resolves after create commits. */
  trackRequest: {
    label: string;
    /** staged trk.* ops for the track.ops step. */
    ops: Record<string, unknown>[];
    stepLabels: string[];
    /** governed command per step — parallels stepLabels exactly. */
    stepCommands: string[];
    /** track.create payload when the plan creates (null = existing). */
    create: Record<string, unknown> | null;
    /** run/retrack params for the final step (null = no job step). */
    run: { fromFrame: number; toFrame: number;
           direction: "forward" | "backward" | "both";
           retrack: boolean } | null;
    /** index of the next uncommitted step (0..stepLabels.length). */
    stepIndex: number;
    /** track id produced by the create step (null = existing row). */
    createdTrackId: string | null;
    /** existing track targeted by ops/run (no create step). */
    targetTrackId: string | null;
    /** pinned source geometry captured at interpret time. */
    source: { assetId: string; w: number; h: number;
              frames: number } | null;
    /** the clip context the plan was pinned to. */
    clipId: string;
  } | null;
  /** AVEP-4-I2 — resolved masking request: the ORDERED plan of
   * governed mask.* commands produced by the bounded mask grammar —
   * create → ops → reorder → duplicate → delete, each step
   * previewing + committing separately, strictly in order; the
   * ops/reorder steps' mask id resolves after create commits. */
  maskRequest: {
    label: string;
    /** staged mask.* ops for the mask.ops step. */
    ops: Record<string, unknown>[];
    stepLabels: string[];
    /** governed command per step — parallels stepLabels exactly. */
    stepCommands: string[];
    /** mask.create payload when the plan creates (null = existing). */
    create: Record<string, unknown> | null;
    /** reordered stack membership for the mask.reorder step. */
    reorder: string[] | null;
    /** index of the next uncommitted step (0..stepLabels.length). */
    stepIndex: number;
    /** mask id produced by the create step (null = existing row). */
    createdMaskId: string | null;
    /** existing mask targeted by the steps (no create step). */
    targetMaskId: string | null;
    /** the clip context the plan was pinned to. */
    clipId: string;
  } | null;
  /** AVEP-4-I3 — resolved tracking-camera request: the ORDERED plan
   * of governed trackcamera.* commands produced by the bounded
   * tracking-camera grammar — create → ops, each step previewing +
   * committing separately, strictly in order; the ops step's binding
   * id resolves after create commits (1:1 per camera, resolved from
   * the binding library by camera_id). */
  trackCamRequest: {
    label: string;
    /** staged tcam.* ops for the trackcamera.ops step. */
    ops: Record<string, unknown>[];
    stepLabels: string[];
    /** governed command per step — parallels stepLabels exactly. */
    stepCommands: string[];
    /** index of the next uncommitted step (0..stepLabels.length). */
    stepIndex: number;
    /** camera the binding targets (resolved at interpret time). */
    targetCameraId: string;
    /** binding id produced by the create step (null = existing row,
     * resolved from the binding library by camera_id). */
    createdBindingId: string | null;
    /** track ids the plan targets (interpret-time resolution). */
    targetTrackIds: string[];
    /** the timeline the plan scopes to (null = unscoped binding). */
    timelineId: string | null;
    /** the clip context the plan was pinned to. */
    clipId: string;
  } | null;
  /** AVEP-P4 — resolved preview-render request: the bounded
   * preview.preview grammar's plan — a governed
   * timeline.preview.render or timeline.preview.clear command pinned
   * at interpret time (interval, quality, timeline). It previews +
   * commits only on explicit approval — never on parsing. */
  previewRequest: {
    label: string;
    /** P-5 — null when the plan is presentation-only (mode select)
     * or informational (coverage explain): no governed command. */
    command: "timeline.preview.render" | "timeline.preview.clear" | null;
    startFrame: number | null;
    endFrame: number | null;
    profile: string | null;
    /** P-5 — unified hybrid mode to apply on approval (store-level
     * presentation preference; never a timeline mutation). */
    mode?: "auto" | "original" | "proxy" | "rendered" | null;
    /** P-5 — the plan asks for an honest coverage explanation at the
     * playhead; the panel reads the live coverage map. */
    coverage?: boolean;
    /** tl frame the plan was pinned to (interpret-time playhead). */
    pinnedFrame: number;
    timelineId: string;
  } | null;
  /** AVEP-4-I4 — resolved tracking-workspace request: the ORDERED
   * plan produced by the bounded tracking-workspace grammar —
   * governed steps (track, mask, trackcamera command families)
   * preview + commit separately in order; presentation steps
   * (navigate/filter/explain) carry command:null and execute as
   * workspace actions on approval — never as unreviewed side
   * effects. */
  trackingWsRequest: {
    label: string;
    /** ordered steps — governed or presentation. */
    steps: {
      label: string;
      /** governed command type, or null = presentation action. */
      command: string | null;
      /** staged ops for *.ops commands. */
      ops?: Record<string, unknown>[];
      /** full payload for non-ops commands (create/retrack). */
      payload?: Record<string, unknown>;
      /** presentation actions. */
      navSrcFrame?: number;
      filter?: Record<string, unknown>;
      explain?: string[];
    }[];
    /** index of the next unapplied step. */
    stepIndex: number;
    /** ids resolved at step time (created rows + picked target). */
    createdMaskId: string | null;
    createdBindingId: string | null;
    targetTrackId: string | null;
    /** the clip/timeline context the plan was pinned to. */
    clipId: string;
    timelineId: string;
  } | null;
  /** AVEP-4-I5 — resolved compositing request: the ORDERED plan
   * produced by the bounded composite grammar (one of the twelve
   * mandated recipe intents) — governed steps
   * (timeline.composite.* + supporting timeline commands) preview +
   * commit separately in order; presentation steps (navigate /
   * explain) carry command:null and execute as workspace actions on
   * approval — never as unreviewed side effects. */
  compositeRequest: {
    label: string;
    /** the recipe intent that produced this plan. */
    recipe: string;
    steps: {
      label: string;
      /** governed command type, or null = presentation action. */
      command: string | null;
      /** staged ops for timeline.composite.ops. */
      ops?: Record<string, unknown>[];
      /** full payload for non-ops composite commands. */
      payload?: Record<string, unknown>;
      /** presentation actions. */
      navTab?: string;
      explain?: string[];
    }[];
    /** index of the next unapplied step. */
    stepIndex: number;
    /** ids the plan resolved at interpret time. */
    targetClipId: string | null;
    sourceClipId: string | null;
    /** the clip/timeline context the plan was pinned to. */
    clipId: string;
    timelineId: string;
  } | null;
  note: string | null;
}
export const EMPTY_ASSISTANT_SESSION: AssistantSession = {
  recipeId: null, prompt: "", overrides: {}, stagedOpsJson: null,
  graphRequest: null, presetRequest: null, spatialRequest: null,
  cameraRequest: null, followRequest: null, previewRequest: null,
  trackRequest: null, maskRequest: null, trackCamRequest: null,
  trackingWsRequest: null, compositeRequest: null,
  note: null,
};

interface AppState {
  ready: boolean;
  wsConnected: boolean;
  page: Page;
  workspaceTab: WorkspaceTab;
  workspaceMode: WorkspaceMode;
  projects: ProjectCard[];
  currentProjectId: string | null;
  jobs: Record<string, Job>;
  assetsPage: AssetPage | null;
  assetKindFilter: string;
  assetQuery: string;
  assetMissingOnly: boolean;
  assetsOffset: number;
  assetsLoading: boolean;
  entities: Record<string, Entity[]>;
  entityRevisions: Record<string, EntityRevision[]>;
  backups: BackupRun[];
  storyboard: StoryboardScene[];
  entityAssets: EntityAssetLink[];
  locations: StorageLocation[];
  hardware: HardwareReport | null;
  adapters: AdapterProfile[];
  models: ModelCatalogEntry[];
  artifacts: ModelArtifact[];
  gpuState: GpuSchedulerState | null;
  generateShotId: string | null;
  promptDraft: string;
  /** AVEP-1-I4 — shared editing-workspace context: which timeline,
   * clip and timeline-frame playhead the unified editing surfaces
   * (Guided Edit / Professional / Animation) are focused on. Each
   * surface owns its local view state but publishes/seeds these so
   * switching workspaces carries the edit target across. */
  editTimelineId: string | null;
  editClipId: string | null;
  editFrame: number;
  /** I4-Q — selected track (follows the focused clip where the
   * surface has no independent track picker). */
  editTrackId: string | null;
  /** AVEP-4-I2 — selected mask on the focused clip's stack (the
   * same shared-selection rule as editTrackId). */
  editMaskId: string | null;
  /** I4-Q — compatible multi-selection: the full clip selection set
   * (editClipId is the primary/focused member). */
  editClipIds: string[];
  /** I4-Q — a staged governed-edit proposal awaiting explicit
   * approval. Kept in the shared store so switching workspaces NEVER
   * silently discards it; a surface restores it when its timeline
   * matches. Approval stays bound to the planner's own effects —
   * restoring does not approve anything. */
  pendingEdit: PendingEditProposal | null;
  /** AVEP-4-I4 — the tracking-domain proposal envelope. Same
   * switch-preservation rule as pendingEdit; applied only by the
   * tracking workspace, only when its pinned timeline is selected. */
  pendingTrackingEdit: PendingTrackingProposal | null;
  /** AVEP-4-I5 — the compositing-domain proposal envelope. Same
   * switch-preservation rule as pendingEdit; applied only by the
   * compositing workspace / assistant steps, only when its pinned
   * timeline is selected. */
  pendingCompositeEdit: PendingCompositeProposal | null;
  /** AVEP-4-I4 — presentation-only tracking review filter shared by
   * the workspace surfaces and the assistant's review-filter family.
   * Timeline-pinned context; cleared on timeline/project switch. */
  trackingWsFilter: TrackingWsFilter | null;
  /** I4-Q — staged ops queued for one atomic anim.batch (before
   * preview). Same switch-preservation rule as pendingEdit. */
  editBatchDraft: { timelineId: string; ops: Record<string, unknown>[] } | null;
  /** I2 — curve-graph keyframe selection, published by the
   * Animation workspace so the contextual assistant can describe and
   * act on the graph context (channel/param/interp/tangent state).
   * `channelId`/`keyId`/`param` name the FOCUSED key; `keys` carries
   * the full multi-key selection in canonical identity form.
   * Timeline-pinned; cleared on timeline/project switch like the
   * other edit-context fields. Presentation only — never an
   * authoritative selection. */
  editGraphSel: {
    timelineId: string; clipId: string; channelId: string;
    keyId: string; param: string; count: number;
    keys: { channelId: string; keyId: string; param: string }[];
  } | null;
  /** I5 — persistent contextual assistant: open/collapsed UI state
   * (survives workspace switches; project-independent chrome) and the
   * per-timeline recommendation/override context. */
  assistantOpen: boolean;
  assistantSessions: Record<string, AssistantSession>;
  /** P-3 — shared preview source representation: null = Original;
   * otherwise the selected proxy profile ("p540"|"p720"|"p1080").
   * Explicit user selection only — surfaces never auto-escalate. It
   * persists across workspace switches so Guided/Pro/Animation agree;
   * the player reports missing/stale proxies honestly instead of
   * silently substituting. */
  previewProxyProfile: string | null;
  /** P-4 — rendered-segment preview mode (explicit user selection —
   * surfaces never auto-escalate): when on, a ready segment covering
   * the playhead paints the engine's composite; uncovered frames keep
   * the interactive composite with its honest approximate label. */
  previewRenderedMode: boolean;
  /** P-4 — quality profile rendered segments are requested/served at;
   * null = the recommended default (p720). P-5 — now the unified
   * hybrid quality: rendered segments AND source proxies decode at
   * this profile. */
  previewSegmentProfile: string | null;
  /** P-5 — the unified hybrid preview mode (`atomic-hybrid-
   * preview/v1`): auto = the recommended automatic selection
   * (verified rendered > verified proxy > original per interval);
   * original/proxy/rendered = documented faithful preferences.
   * "auto" is the default — it never escalates decode cost beyond
   * verified coverage. */
  previewMode: "auto" | "original" | "proxy" | "rendered";
  setReady: (v: boolean) => void;
  setWsConnected: (v: boolean) => void;
  setPage: (p: Page) => void;
  setWorkspaceTab: (t: WorkspaceTab) => void;
  setWorkspaceMode: (m: WorkspaceMode) => void;
  setProjects: (p: ProjectCard[]) => void;
  /** Patch the stored revision pin after a successful commit so the next
   * expected_revision is correct without a full project refetch —
   * sequential commits in one handler depend on it. */
  applyCommitRevision: (projectId: string, revision: number) => void;
  setCurrentProject: (id: string | null) => void;
  upsertJob: (j: Job) => void;
  hydrateJobs: () => Promise<void>;
  setPromptDraft: (t: string) => void;
  setAssetKindFilter: (k: string) => void;
  setAssetQuery: (q: string) => void;
  setAssetMissingOnly: (v: boolean) => void;
  gotoAssetsPage: (n: number) => void;
  refreshProjects: () => Promise<void>;
  refreshProjectData: () => Promise<void>;
  refreshEntities: (etype: string) => Promise<void>;
  refreshRevisions: (etype: string, entityId: string) => Promise<void>;
  refreshAssets: () => Promise<void>;
  refreshBackups: () => Promise<void>;
  refreshStoryboard: () => Promise<void>;
  refreshEntityAssets: (entityId?: string) => Promise<void>;
  refreshLocations: () => Promise<void>;
  refreshHardware: () => Promise<void>;
  refreshModels: () => Promise<void>;
  setGenerateShotId: (id: string | null) => void;
  selectEditTimeline: (id: string | null) => void;
  selectEditClip: (id: string | null) => void;
  setEditFrame: (f: number) => void;
  setPreviewProxyProfile: (p: string | null) => void;
  setPreviewRenderedMode: (v: boolean) => void;
  setPreviewSegmentProfile: (p: string | null) => void;
  setPreviewMode: (m: "auto" | "original" | "proxy" | "rendered") => void;
  selectEditTrack: (id: string | null) => void;
  selectEditMask: (id: string | null) => void;
  selectEditClips: (ids: string[]) => void;
  setPendingEdit: (p: PendingEditProposal | null) => void;
  setPendingTrackingEdit: (p: PendingTrackingProposal | null) => void;
  setPendingCompositeEdit: (p: PendingCompositeProposal | null) => void;
  setTrackingWsFilter: (f: TrackingWsFilter | null) => void;
  setEditGraphSel: (s: AppState["editGraphSel"]) => void;
  setEditBatchDraft: (
    d: { timelineId: string; ops: Record<string, unknown>[] } | null,
  ) => void;
  setAssistantOpen: (v: boolean) => void;
  setAssistantSession: (
    timelineId: string, s: AssistantSession | null,
  ) => void;
  currentProject: () => ProjectCard | undefined;
}

export const useApp = create<AppState>((set, get) => ({
  ready: false,
  wsConnected: false,
  page: "home",
  workspaceTab: "overview",
  workspaceMode: "guided",
  projects: [],
  currentProjectId: null,
  jobs: {},
  assetsPage: null,
  assetKindFilter: "",
  assetQuery: "",
  assetMissingOnly: false,
  assetsOffset: 0,
  assetsLoading: false,
  entities: { character: [], world: [], location: [] },
  entityRevisions: {},
  backups: [],
  storyboard: [],
  entityAssets: [],
  locations: [],
  hardware: null,
  adapters: [],
  models: [],
  artifacts: [],
  gpuState: null,
  generateShotId: null,
  promptDraft: "",
  editTimelineId: null,
  editClipId: null,
  editFrame: 0,
  editTrackId: null,
  editMaskId: null,
  editClipIds: [],
  pendingEdit: null,
  pendingTrackingEdit: null,
  pendingCompositeEdit: null,
  trackingWsFilter: null,
  editBatchDraft: null,
  editGraphSel: null,
  previewProxyProfile: null,
  previewRenderedMode: false,
  previewSegmentProfile: null,
  previewMode: "auto" as const,
  assistantOpen: false,
  assistantSessions: {},
  setReady: (ready) => set({ ready }),
  setWsConnected: (wsConnected) => set({ wsConnected }),
  setPage: (page) => {
    set({ page });
    if (typeof location !== "undefined") {
      location.hash = page === "project" ? `project/${get().workspaceTab}` : page;
    }
  },
  setWorkspaceTab: (workspaceTab) => {
    set({ workspaceTab });
    if (typeof location !== "undefined" && get().page === "project") {
      location.hash = `project/${workspaceTab}`;
    }
    void get().refreshProjectData();
  },
  setWorkspaceMode: (workspaceMode) => {
    set({ workspaceMode });
    // C5-D — "Guided" depth lands on the First Film wizard.
    if (workspaceMode === "guided" && get().page === "project") {
      get().setWorkspaceTab("first_film");
    }
  },
  setProjects: (projects) => set({ projects }),
  applyCommitRevision: (projectId, revision) =>
    set((s) => ({
      projects: s.projects.map((p) =>
        p.id === projectId && revision > p.revision
          ? { ...p, revision }
          : p),
    })),
  upsertJob: (j) => set((s) => ({ jobs: { ...s.jobs, [j.id]: j } })),
  // R1 — authoritative hydration of app-level ops jobs (imports,
  // downloads, benchmarks) from GET /api/jobs. Merge-only: it never
  // removes entries and never regresses a fresher WS state, so a
  // requeued import becomes visible on (re)connect instead of waiting
  // for the backend's next progress publish. Project rows are left to
  // refreshProjectData — project views own those.
  hydrateJobs: async () => {
    const jobs = await apiFetch<Job[]>("/api/jobs");
    set((s) => {
      let changed = false;
      const next = { ...s.jobs };
      for (const j of jobs) {
        if (j.project_id !== null) continue;
        const m = mergeJobEntry(next[j.id], j);
        if (m !== next[j.id]) { next[j.id] = m; changed = true; }
      }
      return changed ? { jobs: next } : {};
    });
  },
  setPromptDraft: (promptDraft) => set({ promptDraft }),
  setAssetKindFilter: (assetKindFilter) => {
    set({ assetKindFilter, assetsOffset: 0 });
    void get().refreshAssets();
  },
  setAssetQuery: (assetQuery) => {
    set({ assetQuery, assetsOffset: 0 });
    void get().refreshAssets();
  },
  setAssetMissingOnly: (assetMissingOnly) => {
    set({ assetMissingOnly, assetsOffset: 0 });
    void get().refreshAssets();
  },
  gotoAssetsPage: (n) => {
    const page = get().assetsPage;
    const pages = page ? Math.max(1, Math.ceil(page.total / ASSETS_PAGE_SIZE)) : 1;
    const target = Math.min(Math.max(0, n), pages - 1);
    if (target * ASSETS_PAGE_SIZE === get().assetsOffset) return;
    set({ assetsOffset: target * ASSETS_PAGE_SIZE });
    void get().refreshAssets();
  },
  setCurrentProject: (id) => {
    set((s) => ({
      currentProjectId: id,
      // R1 — switching views clears project-scoped state but app-level
      // ops jobs are global; dropping them hid a running import until
      // its next WS event.
      jobs: keepAppLevel(s.jobs),
      assetsPage: null,
      assetQuery: "",
      assetMissingOnly: false,
      assetsOffset: 0,
      assetsLoading: false,
      // P-3 — a proxy selection is per-project derived media; a row in
      // project A is meaningless in B, so the selection resets rather
      // than landing every clip on 'missing'.
      previewProxyProfile: null,
      previewRenderedMode: false,
      previewSegmentProfile: null,
      previewMode: "auto" as const,
      entities: { character: [], world: [], location: [] },
      entityRevisions: {},
      backups: [],
      storyboard: [],
      entityAssets: [],
      promptDraft: "",
      // I4 — the shared editing target is project-scoped.
      editTimelineId: null,
      editClipId: null,
      editFrame: 0,
      editTrackId: null,
      editMaskId: null,
      editClipIds: [],
      pendingEdit: null,
      pendingTrackingEdit: null,
  pendingCompositeEdit: null,
      trackingWsFilter: null,
      editBatchDraft: null,
      editGraphSel: null,
      // I5 — assistant context is project-scoped too: no prompts,
      // recommendations or proposals leak across projects.
      assistantSessions: {},
    }));
    if (id) {
      void apiFetch<{ text: string }>(`/api/projects/${id}/prompt-draft`)
        .then((d) => set({ promptDraft: d.text }))
        .catch(() => {});
      void get().refreshProjectData();
      void get().refreshAssets();
      void get().refreshBackups();
      void get().refreshStoryboard();
      void get().refreshEntityAssets();
      for (const t of ["character", "world", "location"]) void get().refreshEntities(t);
    }
  },
  refreshProjects: async () => {
    const projects = await apiFetch<ProjectCard[]>("/api/projects");
    // Revisions are server-monotonic: an in-flight GET issued before a
    // commit resolved must not regress the pin it already advanced.
    set((s) => ({
      projects: projects.map((p) => {
        const cur = s.projects.find((x) => x.id === p.id);
        return cur && cur.revision > p.revision
          ? { ...p, revision: cur.revision }
          : p;
      }),
    }));
  },
  refreshProjectData: async () => {
    const pid = get().currentProjectId;
    if (!pid) return;
    const [jobs, proj] = await Promise.all([
      apiFetch<Job[]>(`/api/projects/${pid}/jobs`),
      apiFetch<Project>(`/api/projects/${pid}`),
    ]);
    set((s) => {
      // R1 — rebuild: app-level entries are global and stay; this
      // project's rows come fresh from the API but must not regress a
      // newer WS event that landed while the fetch was in flight.
      const next = keepAppLevel(s.jobs);
      for (const j of jobs) next[j.id] = mergeJobEntry(s.jobs[j.id], j);
      return {
        jobs: next,
        // Same monotonic guard for the single-project GET: never let an
        // older response overwrite a newer pinned revision.
        projects: s.projects.map((p) => (p.id === pid
          ? { ...p, ...proj, revision: Math.max(p.revision, proj.revision) }
          : p)),
      };
    });
    void get().refreshProjects();
  },
  refreshEntities: async (etype) => {
    const pid = get().currentProjectId;
    if (!pid) return;
    const rows = await apiFetch<Entity[]>(`/api/projects/${pid}/${etype}?include_archived=true`);
    set((s) => ({ entities: { ...s.entities, [etype]: rows } }));
  },
  refreshRevisions: async (etype, entityId) => {
    const pid = get().currentProjectId;
    if (!pid) return;
    const revs = await apiFetch<EntityRevision[]>(
      `/api/projects/${pid}/${etype}/${entityId}/versions`,
    );
    set((s) => ({ entityRevisions: { ...s.entityRevisions, [entityId]: revs } }));
  },
  refreshAssets: async () => {
    const pid = get().currentProjectId;
    if (!pid) return;
    const { assetKindFilter, assetQuery, assetMissingOnly, assetsOffset } = get();
    const params = new URLSearchParams({ limit: String(ASSETS_PAGE_SIZE), offset: String(assetsOffset) });
    if (assetKindFilter) params.set("kind", assetKindFilter);
    if (assetQuery.trim()) params.set("q", assetQuery.trim());
    if (assetMissingOnly) params.set("status", "missing");
    // Stale-response guard: latest request wins; a slow earlier response
    // (e.g. a page flip racing a search) must not overwrite newer state.
    const seq = ++assetsReqSeq;
    set({ assetsLoading: true });
    try {
      const assetsPage = await apiFetch<AssetPage>(`/api/projects/${pid}/assets?${params}`);
      if (seq === assetsReqSeq) set({ assetsPage, assetsLoading: false });
    } catch (e) {
      if (seq === assetsReqSeq) set({ assetsLoading: false });
      throw e;
    }
  },
  refreshBackups: async () => {
    const pid = get().currentProjectId;
    if (!pid) return;
    const backups = await apiFetch<BackupRun[]>(`/api/projects/${pid}/backups`);
    set({ backups });
  },
  refreshStoryboard: async () => {
    const pid = get().currentProjectId;
    if (!pid) return;
    const storyboard = await apiFetch<StoryboardScene[]>(`/api/projects/${pid}/storyboard`);
    set({ storyboard });
  },
  refreshEntityAssets: async (entityId) => {
    const pid = get().currentProjectId;
    if (!pid) return;
    const entityAssets = await apiFetch<EntityAssetLink[]>(
      `/api/projects/${pid}/entity-assets${entityId ? `?entity_id=${entityId}` : ""}`,
    );
    set({ entityAssets });
  },
  refreshLocations: async () => {
    const locations = await apiFetch<StorageLocation[]>("/api/storage/locations");
    set({ locations });
  },
  refreshHardware: async () => {
    const [hardware, adapters] = await Promise.all([
      apiFetch<HardwareReport>("/api/hardware"),
      apiFetch<AdapterProfile[]>("/api/adapters"),
    ]);
    set({ hardware, adapters });
  },
  refreshModels: async () => {
    const [models, gpuState, artifacts] = await Promise.all([
      apiFetch<ModelCatalogEntry[]>("/api/models"),
      apiFetch<GpuSchedulerState>("/api/gpu/scheduler"),
      apiFetch<ModelArtifact[]>("/api/models/artifacts"),
    ]);
    set({ models, gpuState, artifacts });
  },
  setGenerateShotId: (generateShotId) => set({ generateShotId }),
  // A timeline switch invalidates the clip/track selections that
  // belonged to the previous timeline — but republishing the SAME
  // timeline (a surface mounting with the shared selection) keeps
  // them. The pending proposal and batch draft are timeline-pinned
  // envelopes: they survive the switch so the user can return to the
  // proposal's timeline and still see it.
  selectEditTimeline: (editTimelineId) =>
    set((s) => (s.editTimelineId === editTimelineId
      ? { editTimelineId }
      : { editTimelineId, editClipId: null, editFrame: 0,
          editTrackId: null, editMaskId: null, editClipIds: [],
          trackingWsFilter: null,
          editGraphSel: null })),
  selectEditClip: (editClipId) =>
    set({ editClipId, editGraphSel: null, editMaskId: null }),
  setEditFrame: (editFrame) =>
    set({ editFrame: Math.max(0, Math.floor(editFrame)) }),
  setPreviewProxyProfile: (previewProxyProfile) =>
    set({ previewProxyProfile }),
  setPreviewRenderedMode: (previewRenderedMode) =>
    set({ previewRenderedMode }),
  setPreviewSegmentProfile: (previewSegmentProfile) =>
    set({ previewSegmentProfile }),
  setPreviewMode: (previewMode) => set({ previewMode }),
  selectEditTrack: (editTrackId) => set({ editTrackId }),
  selectEditMask: (editMaskId) => set({ editMaskId }),
  selectEditClips: (editClipIds) =>
    set((s) => {
      const ids = [...new Set(editClipIds)];
      return ids.length === s.editClipIds.length &&
          ids.every((id, i) => s.editClipIds[i] === id)
        ? s
        : { ...s, editClipIds: ids };
    }),
  setPendingEdit: (pendingEdit) => set({ pendingEdit }),
  setPendingTrackingEdit: (pendingTrackingEdit) =>
    set({ pendingTrackingEdit }),
  setPendingCompositeEdit: (pendingCompositeEdit) =>
    set({ pendingCompositeEdit }),
  setTrackingWsFilter: (trackingWsFilter) =>
    set({ trackingWsFilter }),
  setEditGraphSel: (editGraphSel) => set({ editGraphSel }),
  setEditBatchDraft: (editBatchDraft) => set({ editBatchDraft }),
  setAssistantOpen: (assistantOpen) => set({ assistantOpen }),
  setAssistantSession: (timelineId, s) =>
    set((st) => {
      const next = { ...st.assistantSessions };
      if (s === null) delete next[timelineId];
      else next[timelineId] = s;
      return { assistantSessions: next };
    }),
  currentProject: () => get().projects.find((p) => p.id === get().currentProjectId),
}));
