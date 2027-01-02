// API contract types — mirrors backend/app/schemas/api.py.
// Regenerate a fuller client later with `npm run gen:api` (openapi-typescript).

export interface BackendInfo {
  baseUrl: string;
  token: string;
}

export interface Project {
  id: string;
  name: string;
  status: string;
  template: string;
  kind: string;
  aspect_ratio: string;
  width: number;
  height: number;
  fps_num: number;
  fps_den: number;
  style: string;
  storage_location_id: string | null;
  backup_dir: string | null;
  revision: number;
  settings_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ProjectCard extends Project {
  counts: { characters: number; worlds: number; locations: number; assets: number };
  running_jobs: number;
  thumbnail_asset_id: string | null;
}

// ---- C1 providers ----

export interface ProviderSummary {
  key: string;
  label: string;
  category: string; // text | image | video | audio
  account: string;
  status: string;
  status_label: string;
  tier: string; // T1 | T2 | T3 | T4
  method: string;
  access_class: string; // A | B | C | D | E
  enabled: boolean;
  credential_configured: boolean;
  credential_unreadable: boolean;
  capabilities: string[];
  is_mock_only: boolean;
  status_reason: string;
}

export interface CredentialStatus {
  configured: boolean;
  fields: string[];
  set_at: string | null;
  /** Non-secret rotation marker — changes on every credential write. */
  generation?: string | null;
  readable: boolean;
  unreadable_reason: string | null;
}

export interface ProviderStrategy {
  method: string;
  tier: string;
  capabilities: string[];
  automation_permission: string;
  user_interaction: string;
  note: string;
  strategy_id?: string;
  /** User-driven strategies may document a launch surface. */
  connection?: { launch_url?: string | null } | null;
  last_verified?: string | null;
  tos_evidence?: { url?: string | null; checked?: string | null } | null;
}

export interface ProviderDetail extends Omit<ProviderSummary, "capabilities"> {
  auth_methods: string[];
  credential_fields: Array<{ name: string; secret: boolean; required: boolean; hint: string }>;
  base_url: string | null;
  region_selectable: boolean;
  job_model: string | null;
  pricing_model: string | null;
  strategies: ProviderStrategy[];
  models: Array<{
    id: string;
    capability: string;
    /** Catalog-declared generation parameters (C3-B image UI). */
    sizes?: string[];
    qualities?: string[];
    /** True when the implemented contract actually transmits this
     * model's negative_prompt field (C3-C). */
    negative_prompt?: boolean;
    seed?: boolean;
    /** C3-D1 — catalog-declared editing capabilities. A declaration is
     * intent metadata only: img2img additionally requires the provider
     * to have an implemented edits contract (image-contracts
     * img2img_implemented list) before the mode can run. */
    editing?: {
      img2img?: boolean;
      max_reference_images?: number;
      mask_inpaint?: boolean;
      outpaint?: boolean;
      reference_weights?: boolean;
      identity_reference?: boolean;
      note?: string;
    };
    cost_table?: {
      unit?: string;                       // per_image | per_mpixel | per_mtok | per_credit
      rate?: number;
      rates?: Record<string, number>;      // quality-tiered per-image rates
      credits_per_image?: number;
      usd_per_credit?: number;
      assumed_output_tokens?: number;
      input_per_mtok?: number;
      output_per_mtok?: number;
      currency?: string;
      checked?: string;
      source?: string;
      note?: string;
    } | null;
  }>;
  docs_url: string | null;
  tos_url: string | null;
  privacy_summary: string;
  notes: string;
  aliases: string[];
  // C1.5 §5 — documented local-CLI surface; null when none is documented.
  cli: {
    executables: string[];
    platforms: string[];
    install_hint_dirs: string[];
    docs_url: string;
    note: string;
  } | null;
  shared_credential_with: string[];
  settings: Record<string, unknown>;
  region: string | null;
  credential: CredentialStatus;
  capabilities: string[];
}

// ---------- C2 exit gate (Stage A) ----------

export interface LiveProviderStatus {
  enabled: boolean;
  model_id: string | null;
  credential_ref: string | null;
  granted_at: string | null;
  revoked_at: string | null;
  revoked_reason: string | null;
  credential_configured: boolean;
  dispatch_ready: boolean;
  blocked_reason: string | null;
  live_exposure_usd: number;
}

export interface LivePermitArmed {
  provider_key: string;
  model_id: string;
  armed_at: string;
  not_after?: string | null;
  expired?: boolean | null;
  max_cost_usd: string;
  max_output_tokens: number;
  // B2b-L — hashes + rotation marker only; never request content or secrets.
  request_fingerprint?: string | null;
  permit_fingerprint?: string | null;
  credential_generation?: string | null;
}

export interface LiveStatus {
  stage: string;
  global_disabled: boolean;
  global_disabled_at: string | null;
  caps_usd: Record<string, string>;
  global_exposure_usd: number;
  timeouts: Record<string, Record<string, number>>;
  providers: Record<string, LiveProviderStatus>;
  // B2b-P — read-only validation-permit summary (armed record fields
  // only; the prompt is never surfaced).
  permit?: { armed: LivePermitArmed | null; consumed: number };
}

// bridge.cli.detect live response (C1.5 §5) — unauthenticated paths only;
// the durable audit keeps status/counts, never these filesystem details.
export interface CliDetectResult {
  action: string;
  status: "detected" | "not_found" | "unsupported_platform";
  provider_key: string;
  platform: string;
  candidates: Array<{ name: string; path: string; via: string }>;
  skipped_untrusted: number;
  verified: false; // every detected path is explicitly unverified
  reason?: string;
}

export interface ProviderTestResult {
  ok: boolean;
  via: string;
  note?: string | null;
  error?: string | null;
  would_use?: string | null;
  tier?: string | null;
}

/** GET /api/providers/image-contracts — catalog image providers with an
 * implemented generation contract. Everything else is shown disabled;
 * all contracts run on simulated transports in this build. */
export interface ImageContracts {
  implemented: string[];
  /** C3-D2 — strict subset of `implemented`: providers whose contract
   * implements an image-edits (img2img) endpoint. */
  img2img_implemented: string[];
  img2img_adapter_id: string;
  /** C3-D3 — implemented inpaint/outpaint contract subsets. */
  inpaint_implemented?: string[];
  outpaint_implemented?: string[];
  edit_adapter_id?: string;
  adapter_id: string;
  simulated: boolean;
  note: string;
}

// ---- C1.5 access bridge ----

export interface CapabilityEntry {
  capability: string;
  strategy_id: string | null;
  method: string | null;
  tier: string | null;
  status: string; // documented | needs_recheck | refused_prohibited
  stale: boolean;
  verification: string; // always "catalog_documented"
  dispatch: string[]; // bridge actions runnable now, e.g. ["prepare","launch","import"]
  dispatch_blocked: string | null; // stale | t1_not_implemented | informational_only | prohibited
  required_user_action: string; // site_workflow | file_import | reverify_strategy | none_available
  alternate: {
    strategy_id: string | null;
    method: string | null;
    tier: string | null;
  } | null;
}

export interface ProviderCapabilitiesReport {
  provider_key: string;
  evidence_stamp: string;
  provider_status: string;
  enabled: boolean;
  capabilities: CapabilityEntry[];
}

export interface CommandProposal {
  command: Record<string, unknown>;
  summary: string;
  affected: Array<Record<string, unknown>>;
  warnings: string[];
  diff?: Record<string, unknown>;
  estimated_cost: { compute: string; currency_usd: number; requires_approval: boolean };
  /** Authoritative estimate for generation commands — the figure the
   * approval surface MUST display. Null for commands without a catalog
   * estimate; client-side hints are preliminary only. */
  cost_estimate?: {
    est_cost_usd: number | null;
    unit: string | null;
    currency: string;
    is_estimate: boolean;
    simulated: boolean;
    settlement: string;
    rates_checked?: string | null;
  } | null;
  current_revision: number;
  launches_generation: boolean;
  /** C4-A — the actual ordered members of a previewed
   * reference_set_id; the approval commits this as
   * expected_references so a changed set can never slip through. */
  resolved_references?: Array<{ asset_id: string; weight: number | null; sha256: string }> | null;
  /** C4-A — {id, seed, revision} of the previewed set; committed back
   * as expected_set so pinned-seed/metadata edits invalidate too. */
  resolved_set?: { id: string; seed: number | null; revision: number } | null;
  /** C4-B — shot.generate only: the SHOT's generation-relevant state
   * (prompt/source/cast/continuity/revision). Commit pins this as
   * expected_shot — a shot edit after preview refuses the commit. */
  resolved_shot?: Record<string, unknown> | null;
  /** C4-D — shot.video only: resolved generation parameters
   * (model/dims/duration/sampling/source) pinned via expected_params. */
  resolved_params?: Record<string, unknown> | null;
  /** C5-A — timeline ops only: {id, revision, clip_count} pinned via
   * expected_timeline at commit. */
  resolved_timeline?: {
    id: string; revision: number; clip_count: number;
    edl_sha256?: string;   // C5-B - timeline.export pins the EDL bytes
  } | null;

  /** C5-C -- shot.generate/shot.video: the composed prompt record
   * (sections, omissions, conflicts, budget). The approval pins
   * prompt_sha256 as expected_prompt; context edits refuse the commit. */
  resolved_prompt?: {
    prompt_sha256: string;
    prompt: string;
    user_prompt: string | null;
    context_text: string;
    sections: Array<Record<string, unknown>>;
    omitted: string[];
    conflicts: string[];
    warnings: string[];
    budget: { limit: number; used: number; user: number };
    user_over_budget: boolean;
  } | null;
  /** A3 — keyframe.* commands: the keyframe's generation-relevant
   * state (id/revision/prompt/settings/continuity) the approval pins
   * as expected_keyframe at commit. */
  resolved_keyframe?: Record<string, unknown> | null;
  /** I3 — animation-editing commands only: the staged operation
   * effects {operations: [...], clips: [...]} — resolved channel/
   * keyframe targets, resolved stored frames, collision disposition
   * and destructive flags computed by the identical planner commit
   * runs. Provisional (generated) identities are marked, never
   * fabricated. */
  resolved_anim?: { operations: AnimEffect[]; clips: string[] } | null;
  /** AVEP-3-I1 — staged spatial binding effects the approval shows. */
  resolved_spatial?: { operations: SpatialEffect[] } | null;
  /** AVEP-4-I5 — timeline.composite.* commands: the staged composite
   * effects the approval shows (identical planner commit runs). */
  resolved_composite?: { operations: CompositeEffect[] } | null;
  /** AVEP-4-I1 — track.* commands: the resolved track admission state
   * pinned via expected_track_revision at commit. create: the
   * resolved kind/source/clip/timeline; ops/update/delete/apply: the
   * current track_state + staged `operations` (ops) or retrack
   * interval; run: the per-track revisions + resolved interval the
   * job binds. */
  resolved_track?: {
    kind?: string;
    source?: Record<string, unknown>;
    clip_id?: string | null;
    timeline_id?: string | null;
    name?: string;
    enabled?: boolean;
    revision?: number;
    track_ids?: Array<{ id: string; revision: number;
                        kind: string; name: string }>;
    operations?: Array<Record<string, unknown>>;
    interval?: { from_frame: number; to_frame: number } | null;
    retrack_interval?: { from_frame: number; to_frame: number;
                         direction: string | number } | null;
    proposal_sha256?: string | null;
    doc?: Record<string, unknown>;
  } | null;
  /** AVEP-3-I3 — camera.* commands: the resolved camera document
   * (revision + spec; camera.ops adds staged `operations`) pinned via
   * expected_camera_revision at commit. */
  resolved_camera?: (CameraRow & { operations?: CameraEffect[] }) | null;
  /** AVEP-3-I3 — timeline.camera.* only: the resolved assignment
   * scope + camera document + declared replace/assign action. */
  resolved_camera_assignment?: {
    shot_id: string | null;
    existing_assignment: CameraAssignmentRow | null;
    camera?: CameraRow | null;
    camera_id?: string;
    action?: "assign" | "replace" | "unassign";
  } | null;
  /** A4 — clip.* commands: the motion clip's generation-relevant
   * state the approval pins as expected_clip at commit. */
  resolved_clip?: Record<string, unknown> | null;
  /** A5 — dialogue.* commands: the segment's generation-relevant
   * state (id/revision/text/voice/timing) the approval pins as
   * expected_dialogue at commit. */
  resolved_dialogue?: Record<string, unknown> | null;
  /** A5 — dialogue.generate only: the deterministic mock-audio plan
   * (text, voice resolution, estimated duration, sample rate) shown
   * before anything is enqueued. */
  resolved_audio?: {
    simulated: boolean;
    text: string;
    direction?: string;
    voice?: Record<string, unknown> | null;
    sample_rate?: number;
    duration_s?: number;
    language?: string;
  } | null;
  /** A3 — keyframe.compose only: the proposed continuity-aware draft
   * (prompt + source sections) shown before anything is written. */
  resolved_draft?: {
    prompt: string;
    prompt_sha256: string;
    user_prompt: string;
    context_text: string;
    sections: Array<Record<string, unknown>>;
    omitted: string[];
    conflicts: string[];
    warnings: string[];
    budget: { limit: number; used: number; user: number };
  } | null;
  /** A6 — assembly.plan / assembly.apply previews: the deterministic
   * first-cut proposal (lanes + items) or the apply decision walk
   * (per-item insert/keep/skip/replace + stale flag) — discriminated
   * by `"lanes" in` vs `"sources_stale" in`. */
  resolved_assembly?: AssemblyProposal | AssemblyApplyPreview | null;
  /** A7 — cloud.plan previews: capability + credential presence +
   * cost + budget headroom + availability, with the fingerprint a
   * submit pins as plan_fingerprint at commit. */
  resolved_cloud?: CloudPlan | null;
  /** A7 — sim.gpu.work previews: what the scheduler would do with
   * this job right now (admitted device or queue reason). */
  resolved_gpu?: {
    would_schedule: boolean;
    device: number | "cpu" | null;
    queue_reason: string | null;
    slots: GpuSchedulerState["slots"];
    lost_devices: number[];
  } | null;
}

/** A7 — provider-neutral cloud plan (preview + approval record). */
export interface CloudPlan {
  ok: boolean;
  error?: string;
  detail?: string;
  provider_key?: string;
  provider_label?: string;
  access_class?: string;
  task?: string;
  model_id?: string | null;
  task_supported?: boolean;
  status?: string;
  status_label?: string;
  enabled?: boolean;
  credential_required?: boolean;
  credential?: { configured: boolean; fields: string[]; unreadable: boolean } | null;
  environment?: string;             // 'simulated' | 'live' | 'unrouted'
  route_command?: string | null;
  routed?: boolean;
  cost_model?: string;
  est_cost_usd?: number | null;
  max_cost_usd?: number | null;
  reserved_micro?: number;
  budgets?: Array<{ scope: string; limit_micro: number | null; consumed_micro: number; would_exceed: boolean }>;
  over_budget?: string[];
  availability?: string;            // available | disabled | blocked | incompatible | unrouted | over_budget
  unavailable_reason?: string | null;
  would_admit?: boolean;
  simulated?: boolean;
  plan_fingerprint?: string;
  note?: string;
}

/** A6 — one row of a first-cut proposal (assembly.plan preview). */
export interface AssemblyProposalItem {
  key: string;
  kind: string;                       // 'shot' | 'dialogue' | 'audio'
  title?: string;
  scene_id: string | null;
  shot_id: string | null;
  dialogue_id?: string | null;
  motion_clip_id?: string | null;
  asset_id: string | null;
  lane: string;                       // 'video' | 'dialogue' | 'music'
  lane_key?: string;                  // proposal lane key (dialogue2…)
  track_id: string | null;
  start_frames: number;
  extent_frames: number;
  review_status?: string;
  notes?: string;
  flags: {
    missing?: string | null;
    warnings?: string[];
    conflicts?: Array<{ clip_id: string; reason: string }>;
    removed?: string;
  };
  applied?: { clip_id: string | null; state: string } | null;
}

/** A6 — compute_plan output: the full deterministic proposal. */
export interface AssemblyProposal {
  timeline_id: string;
  lanes: Record<string, {
    track_id: string | null; track_name: string | null; kind: string;
    create: { kind: string; name: string } | null;
  }>;
  items: AssemblyProposalItem[];
  removed: Array<Record<string, unknown>>;
  warnings: string[];
  program_frames: number;
  counts: { items: number; missing: number; conflicts: number;
            removed: number };
}

/** A6 — preview_apply output: the apply decision walk. */
export interface AssemblyApplyPreview {
  plan_id: string;
  timeline_id: string;
  sources_stale: boolean;
  resolve_conflicts: string;
  replace_keys: string[];
  items: Array<{ key: string; kind: string; title: string;
                 action: string; reason: string }>;
  counts: { insert: number; keep: number; skip: number; replace: number };
}

/** A6 — a persisted assembly item (serializer output). */
export interface AssemblyItem {
  id: string;
  key: string;
  kind: string;
  position: number;
  scene_id: string | null;
  shot_id: string | null;
  dialogue_id: string | null;
  motion_clip_id: string | null;
  asset_id: string | null;
  track_id: string | null;
  timeline_clip_id: string | null;
  on_timeline: boolean;
  start_frames: number;
  extent_frames: number;
  review_status: string;    // pending | approved | rejected | skipped
  notes: string;
  flags: {
    missing?: string | null;
    conflicts?: Array<Record<string, unknown>>;
    removed?: string;
    warnings?: string[];
  };
  stale: boolean;           // source signature drifted since plan
  source_gone: boolean;
}

/** A6 — the persisted plan row (GET …/assemblies/{id}). */
export interface AssemblyPlan {
  id: string;
  project_id: string;
  timeline_id: string;
  name: string;
  status: string;           // draft | applied
  revision: number;
  created_at: string;
  updated_at: string;
  sources_stale?: boolean;
  proposal?: AssemblyProposal;
  items?: AssemblyItem[];
  counts?: { items: number; missing: number; conflicts: number;
             stale: number };
}

export interface CommitResult {
  command_id: string;
  status: string;
  revision: number;
  idempotent_replay: boolean;
  job_id: string | null;
  duplicate_project_id?: string | null;
  deleted?: boolean;
  warnings: string[];
  bridge?: BridgeResult | null;
}

export interface WatchCandidate {
  name: string;
  path: string;
  size: number;
  mtime: number;
  kind: string;
}

/** C1.5 stage B — live polling state for one provider's watch folder.
 * Candidates are in-memory only; enabling/disabling is an audited
 * bridge.watch.enable/disable command, never a direct settings write. */
export interface WatchStatus {
  enabled: boolean;
  status: "ok" | "degraded" | "off";
  reason: string | null;
  folder_name: string | null;
  candidates: WatchCandidate[];
  last_poll: string | null;
  paused_reason: string | null;
}

export interface BridgeResult {
  action: "prepare" | "launch" | "import" | "watch_scan"
    | "watch_enable" | "watch_disable";
  provider_key: string;
  strategy_id?: string;
  method?: string;
  url?: string | null;
  open_via?: string; // "client_shell" — desktop opens it, backend never can
  prepared_text?: string;
  char_count?: number;
  paste_hint?: string;
  template_applied?: boolean;
  job_id?: string;
  external_source?: Record<string, unknown>;
  // watch_scan results — candidates are read-only listings, never auto-imported
  folder?: string;
  candidates?: WatchCandidate[];
  truncated?: boolean;
}

// ---------- A3: keyframes ----------

export type KeyframeRole = "start" | "end" | "reference" | "intermediate";

export interface Keyframe {
  id: string;
  shot_id: string;
  scene_id: string | null;
  role: KeyframeRole;
  position: number;
  frame_num: number | null;
  frame_den: number | null;
  prompt: string;
  negative_prompt: string;
  settings_json: {
    seed?: number | null;
    model_key?: string | null;
    steps?: number | null;
    cfg?: number | null;
    width?: number | null;
    height?: number | null;
    sampler?: string | null;
  };
  continuity_json: { refs?: Array<{ kind: string; id: string; label?: string }>; notes?: string };
  result_asset_id: string | null;
  result_asset_name?: string | null;
  result_asset_status?: string | null;
  generate_job_id: string | null;
  job_status?: string | null;
  job_progress?: number | null;
  prompt_origin: "user" | "compose";
  status: string;
  revision: number;
}

// ---------- A4: motion clips ----------

export interface MotionClip {
  id: string;
  shot_id: string;
  scene_id: string | null;
  position: number;
  start_keyframe_id: string | null;
  end_keyframe_id: string | null;
  prompt: string;
  negative_prompt: string;
  motion_json: {
    instructions?: string | null;
    intensity?: "subtle" | "moderate" | "strong" | null;
    temporal_consistency?: string | null;
  };
  camera_json: {
    movement?: string | null;
    follow_mode?: string | null;
    follow_targets?: Array<{ kind: string; id?: string; name?: string }> | null;
    follow_params?: Record<string, unknown> | null;
    framing?: string | null;
    subject_placement?: string | null;
    angle?: string | null;
  };
  duration_frames: number | null;
  fps_num: number;
  fps_den: number;
  width: number;
  height: number;
  model_key: string | null;
  seed: number | null;
  continuity_json: { refs?: Array<{ kind: string; id: string; label?: string }> };
  result_asset_id: string | null;
  result_asset_name?: string | null;
  result_asset_status?: string | null;
  generate_job_id: string | null;
  job_status?: string | null;
  job_progress?: number | null;
  prompt_origin: "user" | "compose";
  status: string;
  revision: number;
}

// ---------- A5: dialogue segments ----------

export interface DialogueSegment {
  id: string;
  sp_scene_id: string | null;
  element_id: string | null;
  scene_id: string | null;
  shot_id: string | null;
  character_id: string | null;
  position: number;
  text: string;
  /** Delivery direction (parenthetical) — 'whispered', 'urgent', … */
  direction: string;
  /** Voice overrides layered on the speaker's character profile —
   * {profile_override, style, delivery, emotion}; never a second
   * identity system. */
  voice_json: Record<string, unknown>;
  language: string;
  pronunciation_json: { hints?: Array<{ word: string; say_as: string }> };
  /** Planned rational timing — {start_frames, fps_num, fps_den,
   * timeline_id, duration_s}; the TimelineClip row is the actual
   * placement record. */
  timing_json: Record<string, unknown>;
  seed: number | null;
  model_key: string | null;
  settings_json: Record<string, unknown>;
  result_asset_id: string | null;
  result_asset_name?: string | null;
  result_asset_status?: string | null;
  generate_job_id: string | null;
  job_status?: string | null;
  job_progress?: number | null;
  status: string;
  revision: number;
  // Serializer-resolved fields (not columns):
  speaker_name?: string | null;
  /** Effective voice = character profile + segment overrides;
   * {missing: true} when the speaker has no usable voice. */
  resolved_voice?: Record<string, unknown> | null;
  /** F2 — true when the speaker/voice/element/scene the result was
   * generated against has since drifted; the audio is flagged, never
   * silently replaced. */
  result_stale?: boolean;
}

export interface Job {
  id: string;
  project_id: string | null; // null = app-level job (model downloads)
  adapter_id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress: number;
  message: string;
  error: string | null;
  resumable: boolean;
  output_asset_id: string | null;
  command_id: string | null;
  gpu_index?: number | null;
  model_key?: string | null;
  result_json?: Record<string, unknown> | null;
  progress_json?: JobProgressDetail | null;
  cancel_requested?: boolean;
  attempt_no?: number;
  execution_scope?: string; // "local" | "remote"
  recovery_state?: string | null; // e.g. "needs_reconciliation"
  created_at: string;
  completed_at: string | null;
}

export interface JobProgressDetail {
  /** U-2b-2b — adapter-defined pipeline stage for jobs that report one
   * (model imports: "inspect" | "copy" | "register"). Absent on jobs
   * that only report byte counters. */
  stage?: string;
  bytes_done: number;
  bytes_total: number;
  current_file: string;
  rate_bps: number;
  eta_seconds: number | null;
  elapsed_seconds: number;
  // ---- remote lifecycle fields (C2 cloud jobs; absent on local jobs) ----
  remote_intent?: {
    provider_key?: string;
    model_id?: string | null;
    lifecycle?: string; // "sync" | "async_poll" | "mock"
    simulated?: boolean;
    data_out?: string;
  } | null;
  remote_job_id?: string | null;   // provider op id — synthetic under simulation
  remote_status?: string | null;   // last observed provider status
  remote_outcome?: string | null;  // succeeded | provider_rejected | ambiguous | ...
  reconcile_required?: boolean;
  transport_simulated?: boolean;
  remote_note?: string | null;
  remote_polls?: number;
  usage_json?: Record<string, unknown> | null;
}

export interface Asset {
  id: string;
  project_id: string;
  name: string;
  kind: string;
  origin: string;
  scope: string;
  status: string;
  uri: string;
  sha256: string;
  byte_size: number;
  current_version_id: string | null;
  created_at: string;
  provenance_json?: Record<string, unknown>;
  media_json?: Record<string, unknown>;
}

/** One asset version row — `media_json` carries the media probe
 * ({probe: {width, height, fps, frames, duration_s, codec, ok}}). */
export interface AssetVersion {
  id: string;
  asset_id: string;
  version_no: number;
  sha256: string;
  media_json: {
    probe?: { ok?: boolean; width?: number; height?: number;
              fps?: number; frames?: number; duration_s?: number;
              codec?: string; [k: string]: unknown };
    [k: string]: unknown;
  };
  created_at: string;
}

/** P-3 — a source-media proxy lifecycle row (app/domain/proxy.py
 * `out_dict` + the list route's `file_url`). Proxies are derived
 * preview media: never part of export plans, backups or timeline
 * authority — the player binds them explicitly per selection. */
export interface MediaProxy {
  id: string;
  asset_id: string;
  source_version_id: string | null;
  source_sha256: string;
  profile: string;               // "p540" | "p720" | "p1080"
  fingerprint: string;
  /** generating | ready | failed | stale | missing — 'stale' and
   * 'missing' are honest server-side states (source replaced / CAS
   * blob gone), not client guesses. */
  status: string;
  proxy_sha256: string | null;
  byte_size: number | null;
  width: number | null;
  height: number | null;
  fps: string | null;
  duration_s: number | null;
  codec: string | null;
  frames: number | null;
  job_id: string | null;
  error: string | null;
  /** Present iff the row is servable (ready + fresh + verified blob). */
  file_url: string | null;
  contract: Record<string, unknown>;
  created_at: string | null;
  updated_at: string | null;
}

export interface ProxyListResponse {
  proxies: MediaProxy[];
  profiles?: Record<string, { label: string; max_h: number }>;
  default_profile?: string;
  quota_bytes?: number;
  used_bytes?: number;
  admission?: { admitted: boolean; reasons: string[] };
}

/** P-4 — a rendered preview-segment lifecycle row. The segment is a
 * video-only H.264/MP4 render of one half-open global-frame interval
 * of the committed timeline, produced under the versioned
 * previewsegment/v1 contract by the canonical i5render/v1 engine. */
export interface PreviewSegment {
  id: string;
  timeline_id: string;
  timeline_revision: number;
  edl_sha256: string;
  /** Half-open global-frame interval [start_frame, end_frame). */
  start_frame: number;
  end_frame: number;
  fps_num: number;
  fps_den: number;
  profile: string;               // "p540" | "p720" | "p1080"
  fingerprint: string;
  /** generating | ready | failed | stale | missing — honest
   * server-side states, never client guesses. */
  status: string;
  segment_sha256: string | null;
  byte_size: number | null;
  width: number | null;
  height: number | null;
  fps: string | null;
  duration_s: number | null;
  codec: string | null;
  frames: number | null;
  job_id: string | null;
  error: string | null;
  /** Present iff the row is servable (ready + fresh + verified). */
  file_url: string | null;
  contract: Record<string, unknown>;
  created_at: string | null;
  updated_at: string | null;
}

export interface PreviewSegmentListResponse {
  segments: PreviewSegment[];
  profiles?: Record<string, { label: string; max_h: number }>;
  default_profile?: string;
  quota_bytes?: number;
  used_bytes?: number;
  max_segment_frames?: number;
  edl_sha256?: string | null;
}

/* ── P-5 — atomic-hybrid-preview/v1 canonical coverage map ── */

export type HybridMode = "auto" | "original" | "proxy" | "rendered";

export interface CoverageInterval {
  /** Half-open global-frame interval [start, end). */
  start: number;
  end: number;
  /** True when committed cinematic content escapes the interactive
   * composite (enabled spatial binding, enabled clip/timeline-scope
   * virtual camera) — only a verified rendered segment may serve. */
  requires_rendered: boolean;
  reasons: string[];
  /** "eligible" | "ineligible" — interactive composite on originals. */
  original: string;
  /** "ready" | "partial" | "missing" | "n/a" — verified proxy
   * coverage of every presenting clip's asset at the profile. */
  proxy: string;
  /** "ready" | "generating" | "failed" | "stale" | "missing" —
   * verified rendered coverage of the whole interval at the
   * profile. */
  rendered: string;
  visual_clips: number;
}

export interface PreviewCoverageDoc {
  recipe: string;             // "atomic-hybrid-preview/v1"
  project_id: string;
  timeline_id: string;
  revision: number;
  edl_sha256: string;
  fps_num: number;
  fps_den: number;
  profile: string;
  modes: string[];
  default_mode: string;
  default_profile: string;
  intervals: CoverageInterval[];
  limits: {
    max_segment_frames: number;
    max_queued_jobs: number;
    max_pending_frames: number;
    max_request_bytes: number;
    aggregate_cap_bytes: number;
    reserve_bytes: number;
    prefetch_lookahead_frames: number;
    max_auto_requests: number;
  };
}

export interface RuntimeInstallInfo {
  status: string;
  version?: string;
  install_dir?: string;
  exe_path?: string;
  verified?: boolean;
}

export interface RuntimeInfo {
  key: string;
  display_name: string;
  backends: string[];
  install?: RuntimeInstallInfo | null;
  installs?: Record<string, RuntimeInstallInfo>;
}

export interface AssetPage {
  items: Asset[];
  total: number;
  offset: number;
  limit: number;
}

export interface Entity {
  id: string;
  project_id: string;
  name: string;
  summary: string;
  status: string;
  revision: number;
  created_at: string;
  updated_at: string;
  world_id?: string | null;
  data: Record<string, unknown>;
}

export interface EntityRevision {
  id: string;
  entity_type: string;
  entity_id: string;
  revision: number;
  summary: string;
  snapshot_json: Record<string, unknown>;
  created_at: string;
}

// ---------- storyboard (M2) ----------

export interface CastMember {
  id: string;
  character_id: string;
  position: number;
  character: { id: string; name: string; status: string };

  role?: string | null;
  notes_json?: Record<string, unknown> | null;
  wardrobe_variant?: string | null;
  blocking?: string | null;
  expression?: string | null;
  emotion?: string | null;
  action_instructions?: string | null;
  dialogue?: string | null;
  voice_override?: string | null;
  model_ref?: string | null;
  lora_json?: unknown[] | null;
  continuity_json?: Record<string, unknown> | null;
  reference_ids_json?: unknown[] | null;
  ext_json?: Record<string, unknown> | null;
  /** "shot" = own row (per-shot override) · "scene" = inherited from scene cast */
  source?: "shot" | "scene" | null;
}

export interface Shot {
  id: string;
  project_id: string;
  scene_id: string;
  title: string;
  description: string;
  intent: string;
  prompt: string;
  shot_type: string;
  duration_sec: number;
  position: number;
  status: string;
  location_id: string | null;
  thumbnail_asset_id: string | null;
  /** C4-B — generation bindings (character ref set + img2img source) */
  reference_set_id: string | null;
  source_asset_id: string | null;
  continuity_json: Record<string, unknown>;
  /** A2 — shot planning document (camera/framing/notes); never touched
   * by screenplay sync. Shape validated by the backend. */
  planning_json?: ShotPlanning;
  revision: number;
  created_at: string;
  updated_at: string;
}

/** A2 — validated shot-planning document (planning_json). */
export interface ShotPlanning {
  camera?: {
    angle?: string;
    movement?: string;
    follow_mode?: string;
    follow_params?: Record<string, unknown>;
    follow_targets?: ({ kind: "character"; id: string }
      | { kind: "label"; name: string })[];
  };
  framing?: string;
  subject_placement?: string;
  fps?: { num: number; den: number; frames?: number };
  continuity_refs?: { kind: string; id: string }[];
  lighting?: string;
  action_notes?: string;
  notes?: string;
}

/** A2 — one shot-scoped CAS association on the storyboard card. */
export interface ShotMediaLink {
  link_id: string;
  asset_id: string;
  role: string;
  label: string;
  position: number;
  asset_name: string;
  asset_status: string;
  missing: boolean;
}

export interface StoryboardShot {
  shot: Shot;
  location_name: string;
  cast: CastMember[];
  /** Scene-cast members without an own row in this shot — inherited state. */
  inherited: CastMember[];
  /** A2 — CAS links + missing-media flags (values are link_ids, or the
   * tags "thumbnail"/"source" for direct bindings). */
  media?: { assets: ShotMediaLink[]; missing: string[] };
  /** A3 — compact keyframe summary for card badges. */
  keyframes?: { count: number; roles: string[]; with_result: number };
  /** A4 — compact motion-clip summary for card badges. */
  clips?: { count: number; with_result: number };
  /** A5 — compact dialogue-segment summary for card badges. */
  dialogue?: { count: number; with_result: number };
  /** C4-C — durable per-shot generation state (backend-authoritative). */
  generation?: {
    output_count: number;
    latest_asset_id: string | null;
    latest_asset_at: string | null;
    latest_job_id: string | null;
    latest_job_status: string | null;
    latest_job_kind: string | null;
    latest_job_at: string | null;
    video_count: number;
    latest_video_id: string | null;
    latest_video_duration_s: number | null;
  } | null;
}

export interface Scene {
  id: string;
  project_id: string;
  title: string;
  description: string;
  intent: string;
  position: number;
  status: string;
  world_id: string | null;
  location_id: string | null;
  continuity_json: Record<string, unknown>;
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface StoryboardScene {
  scene: Scene;
  location_name: string;
  cast: CastMember[];
  shots: StoryboardShot[];
}

export interface EntityAssetLink {
  id: string;
  project_id: string;
  entity_type: string;
  entity_id: string;
  asset_id: string;
  role: string;
  label: string;
  position: number;
  weight: number | null;
  set_id: string | null;
  created_at: string;
}

/** C4-A — named character reference set. Membership lives on the
 * entity-asset links (set_id); the set row carries the group metadata
 * plus the optional pinned-seed guidance. */
export interface ReferenceSet {
  id: string;
  project_id: string;
  character_id: string;
  name: string;
  seed: number | null;
  notes: string;
  position: number;
  status: string;
  revision: number;
  member_count: number;
  created_at: string;
}

export interface StorageLocation {
  id: string;
  label: string;
  root_path: string;
  kind: string;
  status: string;
  is_default: boolean;
  created_at: string;
}

export interface BackupRun {
  id: string;
  project_id: string | null;
  project_name: string;
  kind: string;
  status: string;
  package_path: string;
  package_sha256: string;
  byte_size: number;
  destination_dir: string;
  bytes_total: number;
  stats_json: Record<string, unknown>;
  job_id: string | null;
  error: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface BackupDestination {
  dir: string;
  source: string;
  app_default_dir: string;
  builtin_dir: string;
  project_override: string;
  estimated_bytes: number;
  path: string;
  exists: boolean;
  writable: boolean;
  free_bytes: number;
  needed_bytes: number;
  errors: string[];
  warnings: string[];
}

export interface PackagePreview {
  project_name: string;
  format_version: number;
  created_at: string | null;
  counts: Record<string, number>;
  files: number;
  byte_size: number;
}

export interface SharedAsset {
  asset: Asset;
  source_project_name: string;
  linked_here: boolean;
}

export interface HardwareReport {
  probed_at: number;
  os: { system: string; release: string; version: string };
  cpu: { name: string; physical_cores: number | null; logical_cores: number | null };
  memory: { total_bytes: number; available_bytes: number };
  gpus: Array<{
    index: number;
    name: string | null;
    vendor: string;
    vram_bytes: number | null;
    vram_source?: string;
    vram_free_bytes?: number | null;
    vram_capped_at_4gb: boolean;
    driver_version: string | null;
    inference_capable: boolean | null;
  }>;
  disks: Array<{ mount: string; fstype: string; total_bytes: number; free_bytes: number }>;
  backends?: Record<string, { available: boolean; measured?: boolean; icd_count?: number }>;
  runtimes: {
    python: string;
    ffmpeg: { available: boolean; version: string | null; path: string | null };
    torch_installed: boolean;
    cuda_detected: boolean | null;
  };
  hardware_profile: string | null;
}

// ---------- models & generation (M3) ----------

export type CompatStatus =
  | "compatible" | "limited" | "unsupported" | "unknown"
  | "restricted" | "unavailable" | "planned";

export type SupportTier = "production" | "tested" | "experimental" | "planned";
export type Modality = "image" | "video" | "audio" | "multimodal" | "lora";

export interface Compatibility {
  status: CompatStatus;
  support?: SupportTier;
  modality?: Modality;
  modes?: string[];
  reasons: string[];
  warnings: string[];
  suggested: Record<string, unknown>;
  estimate: { vram_bytes: number | null; basis: string };
}

export interface ModelInstall {
  id?: string;
  status: string; // not_installed | downloading | verifying | installed | failed | removed
  install_root?: string;
  rel_dir?: string;
  file_name?: string;
  byte_size?: number;
  verified?: boolean;
  version?: string;
  error?: string | null;
  created_at?: string | null;
}

/** OD221 — presence probe for the adopt affordance (existence + size
 *  only; the adopt job re-verifies every byte). */
export interface ModelLocalDetectOut {
  model_key: string;
  files: Array<{
    name: string;
    role: string;
    present: boolean;
    size_bytes: number;
    expected_bytes: number;
    size_match: boolean;
  }>;
  all_present: boolean;
}

export interface ModelCatalogEntry {
  key: string;
  display_name: string;
  family: string;
  version: string;
  adapter_id: string;
  format: string;
  source: Record<string, unknown>;
  license: { name: string; url: string; commercial_ok: boolean; notes: string };
  files: Array<{ name: string; size_bytes: number; sha256: string | null }>;
  download_bytes: number;
  requirements: {
    min_vram_bytes?: number; rec_vram_bytes?: number;
    min_ram_bytes?: number; min_disk_bytes?: number; backends?: string[];
  };
  capabilities: {
    tasks?: string[];
    negative_prompt?: boolean;
    seed?: boolean;
    sizes?: { min?: number; max?: number; step?: number; presets?: Array<{ w: number; h: number; label: string }> };
    steps?: { min?: number; max?: number; default?: number };
    cfg?: { min?: number; max?: number; default?: number };
    samplers?: string[];
    schedulers?: string[];
    batch?: { min?: number; max?: number; default?: number };
    ref_images?: boolean;
    lora?: boolean;
    /** G2-B — modality:"lora" entries declare which adapter role they fill. */
    lora_role?: "identity" | "style";
    precision?: string[];
    gpu_selection?: boolean;
    cpu_fallback?: boolean;
    resolutions?: string[];
    aspect_ratios?: string[];
    durations_s?: { min?: number; max?: number };
    fps?: number[];
    audio?: boolean;
    multi_shot?: boolean;
    character_consistency?: boolean;
    strengths?: string[];
  };
  runtime_key: string;
  support: SupportTier;
  modality: Modality;
  modes: string[];
  notes: string;
  install: ModelInstall | null;
  compatibility: Compatibility;
}


// ---------- U-1: universal model/adapter registry ----------

/** U-1 — read-only artifact registry row. `install` is projected from
 * the authoritative model_installs row; the artifact row stores no
 * install state of its own. `managed_by` is the ownership boundary:
 * "atomic" = app-managed under the models root; "external" = referenced
 * in place, never modified by the app. */
export interface ModelArtifact {
  artifact_id: string;
  display_name: string;
  kind: "model" | "adapter" | "auxiliary" | string;
  arch: string;
  family: string;
  modality: string;
  fmt: string;
  role: string;
  version: string;
  source_type: "catalog" | "import" | "discovered" | "trained" | string;
  managed_by: "atomic" | "external" | string;
  uri: string | null;
  content_sha256: string | null;
  byte_size: number;
  license: Record<string, unknown>;
  support_tier: string;
  enabled: boolean;
  tags: string[];
  meta: Record<string, unknown>;
  install_id: string | null;
  install: { status: string } & Record<string, unknown>;
}

/** U-2a/U-2b-1 — authenticated artifact detail view: the only surface
 * carrying `source_uri` (the user's original absolute path) and the
 * full sanitized inspection report. Fetch lazily — never bulk-load. */
export interface ModelArtifactDetail extends ModelArtifact {
  source_uri: string | null;
  imported_at: string | null;
  import_report: {
    fmt?: string;
    suggested_arch?: string;
    suggested_role?: string;
    sha256?: string;
    byte_size?: number;
    hashed_at?: string;
    tensor_count?: number;
    metadata?: Record<string, unknown>;
    warnings?: string[];
    evidence?: Record<string, unknown>;
    /** U-2b-2a — sanitized managed-copy provenance (basename-only
     * dest_rel, never an absolute managed path). */
    copy?: Record<string, unknown>;
    /** U-2b-2a — stamped by the metadata-only release action. */
    release?: {
      managed_copy_released_at?: string;
      last_uri_rel?: string;
    };
  };
  /** U-2b-2a — live managed-copy state; present only on managed import
   * rows. `present` is an existence probe, NOT content verification. */
  managed_copy?: {
    present: boolean;
    dest_rel: string | null;
    provenance: "published" | "adopted" | null;
    published_at: string | null;
  } | null;
}

/** U-2a — enqueue response for a reference-only model import. */
export interface ModelImportOut {
  job_id: string;
  status: string;
}

/** U-2b-2a — metadata-only release result. `already` marks the
 * idempotent no-op; no managed bytes are ever deleted. */
export interface ManagedCopyReleaseOut {
  artifact_id: string;
  released: boolean;
  already: boolean;
}

/** U-2b-2b — read-only import-mode capability probe. Managed copy may
 * be offered only when managed_copy_enabled is true AND modes contains
 * "managed_copy"; every other shape fails closed to reference-only. */
export interface ImportCapabilitiesOut {
  managed_copy_enabled: boolean;
  modes: string[];
}

// ---------- U-3 model discovery ----------

/** U-3 — a user-approved scan root (management surface; the display
 * path is the verbatim user-approved location). */
export interface DiscoveryRoot {
  root_id: string;
  display_path: string;
  enabled: boolean;
  max_depth: number;
  added_at: string;
  archived_at: string | null;
  last_scan_outcome: string | null;
  last_code: string | null;
  last_scan_at: string | null;
  last_entries_seen: number | null;
  last_candidates: number | null;
  candidate_count: number;
}

/** U-3 — list payload. Contract: NO absolute paths — rel_path is
 * anchored to the owning root, root_label is the root's basename. */
export interface DiscoveryCandidate {
  candidate_id: string;
  name: string;
  rel_path: string;
  root_id: string;
  root_label: string;
  fmt_guess: string;
  byte_size: number;
  presence: "present" | "absent" | string;
  linked_artifact_id: string | null;
  seen_count: number;
  first_seen_at: string;
  last_seen_at: string;
}

/** U-3 — authenticated detail view; the only surface carrying the
 * absolute candidate path. */
export interface DiscoveryCandidateDetail extends DiscoveryCandidate {
  resolved_path: string;
  mtime_ns: number;
  root_display_path: string;
  linked_at: string | null;
}

export interface DiscoveryScanOut {
  job_id: string;
  status: string;
}


// ---------- U-4 five-axis compatibility verdicts ----------

/** U-4b — one persisted verdict for (artifact, runtime). Axes are
 * INDEPENDENT: a missing runtime never masquerades as architecture
 * incompatibility. `stale` is computed live on read (inputs-fingerprint
 * drift), never stored. Carries no absolute paths or provider data.
 * `level` is 0..4 — V5 does not exist. */
export interface CompatVerdict {
  artifact_id: string;
  runtime_key: string;
  arch_axis: "supported" | "unsupported" | "unknown";
  arch_confidence: "tested" | "documented" | "unverified" | null;
  runtime_axis:
    | "operational" | "installed_unverified" | "not_installed"
    | "planned" | "unknown";
  hardware_axis: "fits" | "limited" | "insufficient" | "unknown";
  policy_axis: "eligible" | "restricted" | "blocked";
  level: number;
  domain_levels: Record<string, number>;
  overall:
    | "compatible" | "limited" | "blocked" | "incompatible" | "unknown";
  blocking_axes: string[];
  confidence: string;          // tested | documented | unverified | none
  reasons: string[];
  warnings: string[];
  missing: string[];
  hardware_limits: string[];
  actions: string[];
  stale: boolean;
  ruleset_version: string;
  evaluated_at: string | null;
}

export interface ArtifactCompatOut {
  artifact_id: string;
  verdicts: CompatVerdict[];
}

/** Both U-4b eval POSTs return a durable ops-lane job handle —
 * evaluation is NEVER synchronous; success is only claimable after
 * the job's terminal "succeeded" lands via the jobs store. */
export interface CompatEvalOut {
  job_id: string;
  status: string;
}

export interface CompatRuntimeDecl {
  runtime_key: string;
  display_name: string;
  caps_version: number;
  planned: boolean;
  backends: string[];
  validated_versions: string[];
  families: Record<string, Record<string, unknown>>;
}

/** Read-only description of the active compat ruleset — no install
 * state, no paths. `max_verification_level` is always 4 (V5 deferred). */
export interface CompatRuleset {
  ruleset_version: string;
  families_version: number;
  caps_schema_version: number;
  max_verification_level: number;
  axes: Record<string, string[]>;
  runtimes: CompatRuntimeDecl[];
}


// ---------- C5-E: consolidated compatibility ----------

export type AvailabilityClass =
  | "installed_operational" | "installed_limited"
  | "installable" | "planned" | "blocked";

/** S-C5 — machine-readable cause behind an availability class; null when
 * nothing adverse applies. Keeps "blocked" honest instead of lumping
 * license/download/runtime gaps under a hardware failure. */
export type AvailabilityReason =
  | "missing_runtime" | "missing_model_files"
  | "license_restricted" | "download_unavailable"
  | "hardware_incompatible" | "hardware_limited"
  | "compatibility_unknown" | "planned";

export interface RuntimeFlavorState {
  flavor: string;
  backend_available: boolean;
  installed: boolean;
  operational: boolean;
  error: string | null;
  benchmark: Record<string, unknown> | null;
}

export interface CompatRuntime {
  key: string;
  display_name: string;
  version: string;
  license: { name?: string };
  backends: string[];
  est_bytes: number;
  notes: string;
  flavors: RuntimeFlavorState[];
  any_operational: boolean;
  planned: boolean;
}

export interface BenchmarkResult {
  model_key: string;
  model_version: string;
  runtime: { key: string; flavor: string; selection_reason?: string };
  gpu: string | null;
  gpu_index: number | null;
  runs: { run: number; condition: "cold" | "warm"; duration_ms: number; peak_worker_rss_bytes: number | null }[];
  model_file_sha256: string | null;
  driver_version: string | null;
  measurement_limitations: string[];
  median_duration_ms: number;
  peak_worker_rss_bytes: number | null;
  peak_memory_note: string;
  params: Record<string, unknown>;
  estimate_vs_measured: { estimated_vram_bytes: number | null; warning: string };
  measured_at: string;
}

export interface CompatModelEntry extends ModelCatalogEntry {
  availability: AvailabilityClass;
  availability_reason: AvailabilityReason | null;
  runtime: { key: string; known: boolean; installed_flavors: string[];
             flavors: { flavor: string; installed: boolean; operational: boolean; backend_available: boolean }[];
             any_operational: boolean; planned: boolean };
  estimates: { vram_bytes: number | null; ram_bytes: number | null; basis: string };
  resolutions: unknown;
  fps: unknown;
  durations_s: unknown;
  benchmark: BenchmarkResult | null;
  benchmarkable: boolean;
  limitations: string[];
}

export interface CompatibilityReport {
  hardware_profile: { key: string; label: string; detail: string; gpu_count: number; max_vram_bytes: number | null };
  runtimes: CompatRuntime[];
  models: CompatModelEntry[];
}

export interface ModelPreflight {
  model_key: string;
  display_name: string;
  version: string;
  support: string;
  download_bytes: number;
  models_root: string;
  disk_free_bytes: number | null;
  disk_sufficient: boolean;
  est_vram_bytes: number | null;
  est_ram_bytes: number | null;
  estimate_basis: string;
  runtime: { key: string; display_name: string; known: boolean; planned: boolean;
             flavors: { flavor: string; installed: boolean; operational: boolean }[] };
  license: { name?: string; url?: string; commercial_ok: boolean; notes?: string };
  compatibility: { status: string; reasons: string[]; warnings: string[]; suggested: Record<string, unknown> };
  limitations: string[];
  requires_explicit_approval: boolean;
  auto_download: boolean;
  installable: boolean;
  availability_reason: AvailabilityReason | null;
}

export interface ValidationCheck {
  name: string;
  ok: boolean | null;
  detail: string;
  severity?: string;
}

export interface ModelValidation {
  model_key: string;
  read_only: boolean;
  ran_inference: boolean;
  verify_hashes: boolean;
  checks: ValidationCheck[];
  summary: { blocking: number; warning: number; info: number };
  ok: boolean;
}

export interface ModelsDir {
  dir: string;
  source: string;
  builtin_dir: string;
  exists: boolean;
  writable: boolean;
  free_bytes: number | null;
  used_bytes: number;
}

export interface GpuSchedulerState {
  gpu_count: number;
  free: number;
  /** A7 — indexes of devices that vanished while holding
   * reservations; surfaced, never silently freed. */
  lost_devices?: number[];
  /** A7-F5 — true when the inventory came from ATOMIC_HW_JSON:
   * simulated devices are never presented as measured hardware. */
  simulated?: boolean;
  slots: Array<{
    index: number; name: string | null; vendor: string;
    vram_bytes: number | null;
    vram_free_bytes?: number | null;
    /** A7 — usable VRAM after headroom; the admission bound. */
    usable_bytes?: number;
    /** A7 — bytes reserved by running jobs on this device. */
    reserved_bytes?: number;
    free_after_reserve_bytes?: number;
    /** A7 — job_id → reserved bytes held on this device. */
    jobs?: Record<string, number>;
    /** false when the device vanished from the probe while holding
     * reservations — reported, never scheduled onto. */
    present?: boolean;
    busy_job_id: string | null
  }>;
  prefs: { mode?: string; preferred_gpu?: number | null };
}

export interface AdapterProfile {
  adapter_id: string;
  display_name: string;
  adapter_kind: string;
  tasks: string[];
  supports: Record<string, boolean>;
  limits: Record<string, unknown>;
  requires_cloud: boolean;
  cost_model: string;
  lane?: string;
  needs_gpu?: boolean;
  notes: string;
}

export interface WsEvent {
  event: string;
  seq: number;
  project_id: string | null;
  resource_id: string | null;
  ts: number;
  payload: Record<string, unknown>;
}

// ---------- cloud spend reporting (C2.0d; read-only views) ----------

export interface SpendScopeRow {
  scope: "session" | "day" | "month" | "lifetime";
  limit_micro: number | null;
  consumed_micro: number;
  open_micro: number;    // reserved exposure (open holds)
  charged_micro: number; // settled/recorded charges
}

export interface SpendBudgetRow {
  id: string;
  target: "project" | "global";
  scope: string;
  limit_micro: number;
  label: string;
}

export interface SpendSummary {
  environment: "live" | "simulated";
  session_id: string;
  scopes: SpendScopeRow[];
  budgets: SpendBudgetRow[];
}

export interface SpendReservation {
  id: string;
  job_id: string;
  command_id: string | null;
  project_id: string;
  provider_key: string;
  environment: "live" | "simulated";
  status: "open" | "settled" | "released";
  reserved_micro: number;
  remote_job_id: string | null;
  reconcile_count: number;
  reconcile_note: string | null;
  created_at: string | null;
}

// ---------- timelines (C5-A) ----------

/** N1-A — a lane on a timeline. `position` is the stack order
 * (0 = top). */
export interface TimelineTrack {
  id: string;
  project_id: string;
  timeline_id: string;
  kind: string;           // "video" | "audio" | "overlay"
  name: string;
  position: number;
  visible: boolean;
  locked: boolean;
  muted: boolean;
  /** N2-C — lane gain in decibels (0 = unity, −60…+12). */
  gain_db: number;
  /** N2-C — when ≥1 lane is soloed, non-soloed lanes are silent. */
  solo: boolean;
  /** N3-A — JSON keyframe list [{id, at_tl_frames, gain_db}] keyed in
   * ABSOLUTE timeline frames (clip-local clips use `at_frames`). */
  automation_json: string;
  /** N3-A — lane keyframe interpolation: "linear" (dB ramp) | "step". */
  automation_interp: string;
  created_at: string;
}

export interface TimelineClip {
  id: string;
  project_id: string;
  timeline_id: string;
  /** N1-A — owning lane (null only for legacy/orphaned rows). */
  track_id: string | null;
  /** N1-A — integer timeline-frame start on its lane. */
  start_frames: number;
  position: number;
  source_asset_id: string;
  source_version_id: string;
  source_sha256: string;
  in_frame: number;
  out_frame: number;
  src_frames: number;
  src_fps_num: number;
  src_fps_den: number;
  src_duration_s: number;
  /** N2-F — probed-at-insert: the pinned source carries an audio
   * stream. Video-lane clips with this set contribute embedded audio
   * to preview/export. */
  src_has_audio: boolean;
  /** N2-C — per-clip gain in decibels (0 = unity). Audio clips only. */
  gain_db: number;
  /** N2-D — fade length in SOURCE units (samples for audio). */
  fade_in_units: number;
  fade_in_curve: string;   // "linear" | "equal_power"
  fade_out_units: number;
  fade_out_curve: string;
  /** N2-D — JSON keyframe list [{id, at_frames, gain_db}]. */
  automation_json: string;
  /** N2-F — keyframe interpolation: "linear" (dB ramp) | "step". */
  automation_interp: string;
  /** AVEP-1-I2 — persisted animation state (anim_channels rows):
   * {version, channels:[{id, param, time_domain, enabled, static_value,
   * origin_tl_frames, keys:[{id, frame, value, interp, curve?}]}]}. */
  animation?: ClipAnimState | null;
  /** AVEP-3-I1 — persisted spatial binding state
   * ({version, binding|null}); an enabled committed binding is honest
   * refusal state for preview/export. */
  spatial?: ClipSpatialState | null;
  /** AVEP-3-I3 — resolved persisted camera state
   * ({version, camera|null, assignment|null, source}); an enabled
   * committed camera is honest refusal state for preview/export. */
  camera?: ClipCameraState | null;
  /** AVEP-4-I5 — persisted composite/v1 layer state
   * ({version, layer|null}); layer=null is the inert neutral state
   * (byte-identical legacy render path). */
  composite?: ClipCompositeState | null;
  shot_id: string | null;
  scene_id: string | null;
  created_at: string;
}

/** AVEP-1 — persisted animation contracts (anim_channels projection). */
export interface AnimKeyframe {
  id: string;
  /** Stored CHANNEL frame — the displayed clip-local frame is
   * frame + origin_tl_frames for clip_local channels. */
  frame: number;
  value: number;
  interp: "hold" | "linear" | "ease_in_out" | string;
  curve?: Record<string, unknown> | null;
}

export interface AnimChannelRow {
  id: string;
  param: string;
  /** clip_local | source_content are operational; composition and
   * normalized are representation-reserved (read-only). */
  time_domain: string;
  enabled: boolean;
  static_value: number | null;
  /** Coordinate carry — displayed clip-local = stored + origin. */
  origin_tl_frames: number;
  keys: AnimKeyframe[];
}

export interface ClipAnimState {
  version: number;
  channels: AnimChannelRow[];
}

/** AVEP-3-I1 — spatialpath/v1 geometry document (project-owned
 * reusable path; the authoritative parse/validation is
 * backend/app/domain/spatial.py). */
export interface SpatialPathGeometry {
  version: number;
  closed: boolean;
  nodes: { id: string; x: number; y: number }[];
  segments: { id: string; kind: "linear" | "cubic";
              c1?: { x: number; y: number };
              c2?: { x: number; y: number } }[];
}

/** AVEP-3-I1 — one spatial path library row (GET /spatial-paths). */
export interface SpatialPathRow {
  id: string;
  name: string;
  contract: string;
  closed: boolean;
  geometry: SpatialPathGeometry;
  revision: number;
  created_at: string;
  updated_at: string;
}

/** AVEP-3-I2 — the durable spatialtemplate/v1 recipe document stored
 * inside a SpatialTemplateRow (unit-box normalized nodes). */
export interface SpatialTemplateDoc {
  version: 1;
  name?: string;
  created_from?: string;
  closed: boolean;
  nodes: { x: number; y: number }[];
  segments: { kind: "linear" | "cubic";
              c1?: [number, number]; c2?: [number, number] }[];
  defaults?: Record<string, unknown>;
}

/** AVEP-3-I2 — one durable user template row (GET /spatial-templates;
 * project + shared scope). Built-in recipes are frontend code and
 * never appear here. */
export interface SpatialTemplateRow {
  id: string;
  scope: "project" | "shared";
  name: string;
  description: string | null;
  schema_version: number;
  contract: string;
  template: SpatialTemplateDoc;
  provenance: Record<string, unknown>;
  revision: number;
  created_at: string | null;
  updated_at: string | null;
}

/** AVEP-3-I1 — spatialbind/v1 per-clip binding state as persisted on
 * spatial_bindings rows (clip-local/source_content time domains are
 * operational; composition/normalized are representation-reserved and
 * contribute their static progress only). */
export interface SpatialBindingRow {
  version: number;
  id: string;
  clip_id: string;
  path_id: string;
  enabled: boolean;
  /** "parametric" | "distance" */
  mode: string;
  /** "forward" | "reverse" */
  direction: string;
  /** "none" | "tangent" */
  orientation: string;
  orientation_offset_deg: number;
  time_domain: string;
  /** Coordinate carry — displayed clip-local = stored + origin. */
  origin_tl_frames: number;
  static_progress: number | null;
  keys: AnimKeyframe[];
  revision: number;
}

export interface ClipSpatialState {
  version: number;
  binding: SpatialBindingRow | null;
}

/** AVEP-4-I5 — composite/v1 blend modes (composite.py BLEND_MODES).
 * `normal` renders through the legacy overlay node; the other seven
 * render through the blend core. */
export type CompositeBlendMode =
  | "normal" | "multiply" | "screen" | "overlay"
  | "darken" | "lighten" | "add" | "difference";

/** AVEP-4-I5 — composite/v1 track-matte modes; `none` carries no
 * source. `*_inv` negates the sampled matte. */
export type CompositeMatteMode =
  | "none" | "alpha" | "alpha_inv" | "luma" | "luma_inv";

/** AVEP-4-I5 — the layer's committed matte binding
 * (composite/v1 matte sub-document). */
export interface CompositeMatte {
  mode: CompositeMatteMode;
  source_clip_id: string | null;
}

/** AVEP-4-I5 — one clip's composite/v1 layer state as persisted on
 * composite_layers rows. `enabled:false` renders the clip through the
 * byte-identical legacy path; `locked` is edit protection only —
 * render-inert by contract. */
export interface CompositeLayerRow {
  version: number;
  enabled: boolean;
  blend_mode: CompositeBlendMode;
  locked: boolean;
  matte: CompositeMatte;
}

export interface ClipCompositeState {
  version: number;
  layer: CompositeLayerRow | null;
}

/** AVEP-4-I5 — one staged composite effect the approval shows
 * (resolved_composite.operations[]). */
export interface CompositeEffect {
  op: string;
  clip_id: string;
  enabled?: boolean;
  blend_mode?: CompositeBlendMode;
  locked?: boolean;
  mode?: CompositeMatteMode;
  source_clip_id?: string | null;
  creates?: boolean;
  before?: unknown;
}

/** AVEP-3-I3 — a cameraspec/v1 keyframe. Persisted keys carry their
 * backend id; staged keys inside a validated spec may be id-less
 * (provisional — the backend assigns ids at commit). */
export interface CameraKeyframe {
  id: string | null;
  frame: number;
  value: number;
  interp: "hold" | "linear" | "ease_in_out" | string;
  curve?: Record<string, unknown> | null;
}

/** AVEP-3-I3 — the camera's embedded motion-path binding: a
 * spatialbind/v1-shaped sub-document (no row identity; ownership is
 * the camera spec). Validated by the unchanged spatial contract. */
export interface CameraPathBinding {
  version: number;
  path_id: string | null;
  enabled: boolean;
  /** "parametric" | "distance" */
  mode: string;
  /** "forward" | "reverse" */
  direction: string;
  /** "none" | "tangent" */
  orientation: string;
  orientation_offset_deg: number;
  time_domain: string;
  origin_tl_frames: number;
  static_progress: number | null;
  keys: CameraKeyframe[];
}

/** AVEP-3-I3 — cameraspec/v1 channel state for one camera parameter
 * (cx, cy, zoom, rotation_deg, anchor_x, anchor_y). */
export interface CameraChannelState {
  static_value: number | null;
  keys: CameraKeyframe[];
  enabled: boolean;
}

/** AVEP-3-I3 — cameraspec/v1 spec document (the authoritative
 * contract is backend/app/domain/camera.py; cameraEval.ts is the
 * TypeScript mirror). */
export interface CameraSpec {
  version: number;
  channels: Record<string, CameraChannelState>;
  path: CameraPathBinding | null;
}

/** AVEP-3-I3 — one camera library row (GET /cameras). */
export interface CameraRow {
  id: string;
  name: string;
  contract: string;   // "cameraspec/v1"
  enabled: boolean;
  spec: CameraSpec;
  revision: number;
  created_at: string;
  updated_at: string;
}

/** AVEP-3-I3 — one shot-level camera activation row
 * (timeline-scoped; shot_id null = the timeline-wide fallback). */
export interface CameraAssignmentRow {
  id: string;
  timeline_id: string;
  shot_id: string | null;
  camera_id: string;
}

/** AVEP-3-I4 — one follow target: an authored clip identity
 * (kind "clip") with weight + bounds-anchor selection. */
export interface FollowTarget {
  kind: "clip" | string;
  clip_id: string;
  weight: number;
  /** "center" | "top" | "bottom" | "left" | "right" — the framing
   * point inside authoritative bounds; inert for point-only targets. */
  anchor: string;
}

/** AVEP-3-I4 — camerafollow/v1 spec document (the authoritative
 * contract is backend/app/domain/camera_follow.py; followEval.ts is
 * the TypeScript mirror). */
export interface CameraFollowSpec {
  version: number;
  /** "locked" | "smooth" | "lead" | "lag" | "dead_zone" | "custom" */
  mode: string;
  targets: FollowTarget[];
  /** Normalized framing anchor — u/v ∈ [0,1] of the frame. */
  anchor: { u: number; v: number };
  offset: { x: number; y: number };
  /** "both" | "x" | "y" */
  axes: string;
  smoothing: { tau_seconds: number };
  temporal: { lead_frames: number; lag_frames: number };
  /** Normalized dead-zone dims — fractions of comp size, [0,1]. */
  dead_zone: { w: number; h: number };
  framing: { adaptive_zoom: boolean; margin: number;
             min_zoom: number | null; max_zoom: number | null;
             zoom_tau_seconds: number };
  path: { path_id: string | null;
          /** "project" | "offset" */
          mode: string; offset_x: number; offset_y: number };
  override: { enabled: boolean; dx: number; dy: number;
              zoom_scale: number };
  /** "hold" | "refuse" */
  fallback: string;
}

/** AVEP-3-I4 — one camera-follow row (GET /camera-follows). Bound
 * 1:1 to a camera; created disabled by convention. */
export interface CameraFollowRow {
  id: string;
  camera_id: string;
  contract: string;   // "camerafollow/v1"
  enabled: boolean;
  spec: CameraFollowSpec;
  revision: number;
  created_at: string;
  updated_at: string;
}

/** AVEP-3-I3 — resolved persisted camera state on a clip
 * (shot-scoped assignment else timeline fallback else none). */
export interface ClipCameraState {
  version: number;
  camera: { id: string; name: string; enabled: boolean;
            spec: CameraSpec } | null;
  assignment: CameraAssignmentRow | null;
  source: "shot" | "timeline" | null;
  /** AVEP-3-I4 — the follow bound to the resolved camera (inert when
   * disabled or when the camera is disabled). */
  follow: { id: string; enabled: boolean; spec: CameraFollowSpec;
            revision: number } | null;
  /** AVEP-4-I3 — the tracking-camera binding bound to the resolved
   * camera (inert when disabled or when the camera is disabled;
   * mutually exclusive with an enabled follow). */
  trackcamera?: { id: string; enabled: boolean;
                  timeline_id: string | null;
                  spec: TrackCameraSpec; revision: number } | null;
}

/** AVEP-3-I3 — active-camera resolution for one timeline frame
 * (GET .../active-camera?frame=N). */
export interface ActiveCameraResolution {
  clip_id: string | null;
  shot_id: string | null;
  camera_id: string | null;
  assignment_id?: string | null;
  source: "shot" | "timeline" | null;
  enabled?: boolean;
  channel_frame: number;
  camera?: { id: string; name: string; enabled: boolean;
             spec: CameraSpec } | null;
  evaluated?: { params: Record<string, number>;
                path: Record<string, unknown> | null } | null;
}

/** AVEP-3-I4 — deterministic follow evaluation for one timeline
 * frame (GET .../follow-eval?frame=N): the resolved follow document
 * plus the canonical camerafollow/v1 result (authoring evaluation —
 * not rendered output). */
export interface FollowEvalResult {
  status: "resolved" | "unavailable" | "refused";
  /** Present on status "refused" — the actionable reason. */
  reason?: string;
  offset: [number, number] | null;
  zoom: number | null;
  look_at: [number, number] | null;
  params: Record<string, number> | null;
  targets: { clip_id: string; weight: number; anchor: string;
             x: number | null; y: number | null; available: boolean;
             reason: string | null;
             bounds: [number, number, number, number] | null }[];
  path: { u: number; x: number; y: number; path_id: string } | null;
  diagnostics: { window: number; work: number; truncated: boolean;
                 residual: number | null; notes: string[] };
}

export interface FollowEvalOut {
  frame: number;
  resolution: ActiveCameraResolution;
  follow: { id: string; enabled: boolean; revision: number;
            spec: CameraFollowSpec } | null;
  evaluated: FollowEvalResult | null;
}

/* ── AVEP-4-I3 — tracking-assisted cameras (trackcamera/v1) ─────────
 * The authoritative contract is backend/app/domain/track_camera.py;
 * the shapes below mirror its persisted document + read endpoints.
 * Mutations ride the governed trackcamera.* commands — never a
 * direct write. */

/** One declared tracking target: an atomic-track/v1 identity plus an
 * optional clip override, weight/priority/required flags, the
 * normalized anchor inside the tracked geometry and an optional
 * revision pin. */
export interface TrackCameraTarget {
  track_id: string;
  clip_id: string | null;
  weight: number;
  priority: number;
  required: boolean;
  anchor: { u: number; v: number };
  track_revision: number | null;
}

/** trackcamera/v1 spec document. */
export interface TrackCameraSpec {
  version: number;
  targets: TrackCameraTarget[];
  window: { from_frame: number | null; to_frame: number | null };
  composition: {
    /** "center" | "left_third" | "right_third" | "upper_third" |
     *  "lower_third" | "custom" | "group_center" | "safe" */
    preset: string;
    anchor_u: number; anchor_v: number;
    offset_u: number; offset_v: number;
    offset_x: number; offset_y: number;
    headroom: { /** "none" | "fraction" | "anchor" */ mode: string;
                fraction: number };
    lead_room: { /** "none" | "auto" | "authored" */ mode: string;
                 fraction: number;
                 /** [dx, dy] unit vector when mode='authored' */
                 direction: [number, number] | null };
    safe_margin_x: number; safe_margin_y: number;
    strength: number;
  };
  smoothing: { tau_seconds: number;
               dead_zone_w: number; dead_zone_h: number;
               damping: number;
               max_speed: number | null; max_accel: number | null;
               /** "both" | "x" | "y" */ axes: string };
  zoom: { enabled: boolean; occupancy: number; padding: number;
          min_zoom: number | null; max_zoom: number | null;
          tau_seconds: number; dead_zone: number;
          max_rate: number | null; max_accel: number | null };
  confidence: { min: number };
  loss: { /** "hold_last" | "authored" | "refuse" */ policy: string;
          hold_max_frames: number | null;
          reacquire_frames: number;
          min_valid_targets: number;
          /** "report" | "strict" */ revision_policy: string };
  override: { enabled: boolean; dx: number; dy: number;
              zoom_scale: number; contribution_enabled: boolean };
}

/** One tracking-camera binding row (GET /tracking-cameras). Bound
 * 1:1 to a camera; created disabled by convention. */
export interface TrackCameraBindingRow {
  id: string;
  camera_id: string;
  timeline_id: string | null;
  contract: string;   // "trackcamera/v1"
  enabled: boolean;
  spec: TrackCameraSpec;
  revision: number;
  created_at: string;
  updated_at: string;
}

/** Deterministic tracking-camera evaluation at one timeline frame —
 * per-target resolved observation state plus the composed result
 * (authoring evaluation, never rendered output). */
export interface TrackCameraEvalResult {
  status: "resolved" | "held" | "authored" | "unavailable"
        | "refused" | "stale" | "out_of_scope";
  reason?: string;
  offset: [number, number] | null;
  zoom: number | null;
  look_at: [number, number] | null;
  params: Record<string, number> | null;
  targets: { track_id: string; clip_id: string | null;
             weight: number; priority: number; required: boolean;
             valid: boolean; state: string; reason: string | null;
             x: number | null; y: number | null;
             bounds: [number, number, number, number] | null;
             contributes_region: boolean }[];
  flags: { held: boolean; reacquiring: boolean;
           authored_fallback: boolean;
           /** "none" | "constrained" | "unachievable" */
           constrained: string;
           point_only: boolean; stale: boolean };
  diagnostics: { window: number; work: number; truncated: boolean;
                 residual: number | null; notes: string[] };
}

export interface TrackCameraEvalOut {
  frame: number;
  resolution: ActiveCameraResolution;
  binding: { id: string; enabled: boolean; timeline_id: string | null;
             revision: number; spec: TrackCameraSpec } | null;
  evaluated: TrackCameraEvalResult | null;
}

/* ── AVEP-4-I1 — canonical tracking foundation (atomic-track/v1) ────
 * The authoritative contract is backend/app/domain/tracking.py; the
 * shapes below mirror its persisted document + read endpoints only.
 * Mutations ride the governed track.* commands — never a direct
 * write. */

/** The automatic/manual method block. `ncc-template` is the shipped
 * engine; `manual` is correction-only (no engine rows). */
export interface TrackMethod {
  name: "ncc-template" | "manual" | string;
  template_px: number;
  search_radius_px: number;
  min_confidence: number;
  occlude_confidence: number;
  ambiguity_margin: number;
  reacquire_frames: number;
  interp: "linear" | "hold" | string;
  bridge_lost: boolean;
}

/** Pinned source identity — frame geometry is fixed at bind time and
 * never drifts with later asset versions. */
export interface TrackSource {
  asset_id: string | null;
  sha256: string | null;
  width: number;
  height: number;
  frames: number;
  fps_num: number;
  fps_den: number;
}

export type TrackObsKind =
  | "observed" | "occluded" | "lost" | "corrected"
  | "interpolated" | "predicted" | "unavailable";

/** One stored/evaluated observation row — point tracks carry `point`,
 * region tracks `rect`. */
export interface TrackingObservation {
  frame: number;
  kind: TrackObsKind;
  visible: boolean;
  confidence: number | null;
  provenance: Record<string, unknown>;
  correction_id?: string | null;
  point?: [number, number];
  rect?: [number, number, number, number];
}

/** The atomic-track/v1 document — persisted metadata + observations
 * checked as one unit (track_doc). */
export interface TrackingDoc {
  schema: string;           // "atomic-track/v1"
  track_id: string;
  kind: "point" | "rect";
  name: string;
  enabled: boolean;
  method: TrackMethod;
  source: TrackSource;
  clip_id: string | null;
  timeline_id: string | null;
  anchor: ({ frame: number } & (
    { point: [number, number] } |
    { rect: [number, number, number, number] })) | null;
  observations: TrackingObservation[];
  revision: number;
  extension: Record<string, unknown>;
}

/** One tracking row (GET /tracks). */
export interface TrackingTrackRow {
  id: string;
  contract: string;         // "atomic-track/v1"
  kind: "point" | "rect";
  name: string;
  enabled: boolean;
  timeline_id: string | null;
  clip_id: string | null;
  source_asset_id: string;
  doc: TrackingDoc;
  revision: number;
  created_at: string;
  updated_at: string;
}

/** GET .../tracks/{id}/eval?frame=N — authoritative stored row, else
 * policy-derived interpolation, else an explicit unavailable answer. */
export interface TrackEvalOut {
  track_id: string;
  frame: number;
  observation: TrackingObservation;
}

/** GET .../tracks/{id}/eval-range?from=A&to=B — bounded ≤1440 rows. */
export interface TrackEvalRangeOut {
  track_id: string;
  observations: TrackingObservation[];
}

/** GET .../tracks/{id}/map — exact source→timeline→canvas mapping;
 * null answers for ungoverned cases, never approximate coordinates. */
export interface TrackMapOut {
  track_id: string;
  source_frame: number;
  observation: TrackingObservation;
  timeline_frame: number | null;
  canvas: ({ point?: [number, number];
             rect?: [number, number, number, number] } | null);
  fit?: { canvas_w: number; canvas_h: number; scale: number;
          off_x: number; off_y: number };
  available: boolean;
  reason: string | null;
}

/** A completed ops.track.run job's proposal section — the apply path
 * binds it by sha256 + base revision (integrity, not trust). */
export interface TrackProposal {
  schema: string;           // "atomic-track-proposal/v1"
  track_id: string;
  base_revision: number;
  interval: { from_frame: number; to_frame: number };
  direction: "forward" | "backward" | "both" | number;
  observations: TrackingObservation[];
  stats?: Record<string, unknown>;
  method?: TrackMethod;
  proposal_sha256: string;
}

/* ── AVEP-4-I2 — canonical masks ────────────────────────────────── */

/** One member of a clip's maskstack/v1 — a maskshape/v1 document row
 * revisioned like the camera/track libraries. Geometry lives in
 * doc.shape (SOURCE coordinate space); doc.animation channels key
 * geometry/opacity/feather/expansion; doc.binding pins an optional
 * atomic-track/v1 link. */
export interface MaskRow {
  id: string;
  clip_id: string;
  position: number;
  name: string;
  enabled: boolean;
  doc: {
    contract?: string;      // "maskshape/v1"
    id?: string;
    enabled?: boolean;
    name?: string;
    shape: Record<string, unknown> & { kind: string };
    opacity?: number;
    feather?: number;
    expansion?: number;
    inverted?: boolean;
    op?: "add" | "subtract" | "intersect";
    animation?: Record<string, unknown[]>;
    binding?: {
      enabled?: boolean;
      track_id?: string | null;
      ref_frame?: number;
      ref_pos?: [number, number];
      ref_rect?: [number, number, number, number];
      offset?: [number, number];
      mode?: string;
      confidence_min?: number;
      lost_policy?: "hold_last" | "use_authored" | "refuse";
      track_revision?: number;
    } | null;
  };
  revision: number;
  created_at: string;
  updated_at: string;
}

/** GET .../clips/{id}/masks — the clip's ordered stack. */
export interface MaskStackOut {
  clip_id: string;
  masks: MaskRow[];
  stack: { contract: string; masks: Record<string, unknown>[] };
}

/** GET .../masks/{id}/eval?frame=N — resolved geometry + binding
 * status + alpha-plane statistics at one SOURCE frame. */
export interface MaskEvalOut {
  mask_id: string;
  frame: number;
  shape: Record<string, unknown> & { kind: string };
  binding?: {
    enabled?: boolean;
    status?: string;
    reason?: string | null;
    transform?: { dx?: number; sx?: number; sy?: number } | null;
  } | null;
  coverage?: { inside?: number; edge?: number;
               alpha_mean?: number } | null;
}

/** GET .../commands — one governed command journal row (newest
 * first). Used by the mask undo/redo controls. */
export interface CommandJournalEntry {
  id: string;
  project_id: string;
  origin: string;
  command_type: string;
  scope: string;
  status: string;
  payload_json: Record<string, unknown>;
  created_at: string;
}

/** I3 — one staged animation operation's preview effect (resolved_anim
 * .operations[]; also the batch operation element shape). */
export interface AnimEffect {
  op: string;
  clip_id: string;
  action?: string;
  param?: string;
  channel_id?: string | null;
  key_id?: string | null;
  resolved_frame?: number;
  resolved_frame_domain?: string;
  displaced_key_id?: string | null;
  provisional_key?: boolean;
  channel_created?: boolean;
  static_only?: boolean;
  destructive?: boolean;
  removed_keyframes?: number;
  affected_keys?: number;
  scope?: string;
  note?: string;
  /** AVEP-2-I3 — anim.transform effects: the operation family and
   * its per-channel resolved results (moved/displaced counts,
   * boundary segments, rounding + tangent disclosures). */
  family?: string;
  targets?: Array<Record<string, unknown>>;
  before?: unknown;
  after?: unknown;
  changes?: Array<Record<string, unknown>>;
  /** AVEP-2-I4 — anim.preset_apply effects: the resolved library
   * identity, bound parameters, effective placement and the
   * planner's disclosed semantics (reversal, rounding, intensity,
   * bound params, exclusions). */
  preset_id?: string;
  preset_name?: string;
  preset_revision?: number;
  preset_scope?: string;
  params_used?: Record<string, number>;
  duration?: number;
  intensity?: number;
  direction?: string;
  disclosures?: string[];
  replace?: boolean;
}

/** AVEP-3-I1 — one staged spatial binding effect
 * (resolved_spatial.operations[]). */
export interface SpatialEffect {
  op: string;
  clip_id: string;
  path_id?: string;
  binding_id?: string;
  action?: string;
  enabled?: boolean;
  key_id?: string | null;
  resolved_frame?: number;
  resolved_frame_domain?: string;
  displaced_key_id?: string | null;
  provisional_key?: boolean;
  destructive?: boolean;
  removed_keyframes?: number;
  affected_keys?: number;
  before?: unknown;
  after?: unknown;
  note?: string;
}

/** AVEP-3-I3 — one staged camera operation's preview effect
 * (resolved_camera.operations[]). */
export interface CameraEffect {
  op: string;
  param?: string;
  path_id?: string;
  action?: string;
  enabled?: boolean;
  key_id?: string | null;
  resolved_frame?: number;
  resolved_frame_domain?: string;
  displaced_key_id?: string | null;
  provisional_key?: boolean;
  destructive?: boolean;
  removed_keyframes?: number;
  affected_keys?: number;
  before?: unknown;
  after?: unknown;
  note?: string;
}

/** AVEP-2-I4 — one library definition (built-in registry entry or a
 * user row) as the GET /anim-presets endpoints return it. `template`
 * is the canonical atomic-anim-preset/v1 body: template-relative dt
 * offsets, value literals or value_param bindings. */
export interface AnimPresetTemplateKey {
  dt: number;
  value?: number;
  value_param?: string;
  interp: string;
  curve?: Record<string, unknown>;
}
export interface AnimPresetTemplateChannel {
  param: string;
  keys: AnimPresetTemplateKey[];
}
export interface AnimPresetParam {
  name: string;
  type: "number";
  default: number;
  minimum?: number;
  maximum?: number;
  semantic?: string;
}
export interface AnimPreset {
  id: string;
  revision: number;
  schema_version: number;
  /** "builtin" | "project" | "shared". */
  scope: string;
  name: string;
  description: string;
  category: string;
  template: {
    duration: { frames: number; fps_num: number; fps_den: number };
    channels: AnimPresetTemplateChannel[];
    params: AnimPresetParam[];
    compatibility: { export_compatible?: boolean; notes?: string };
  };
  provenance: Record<string, unknown>;
  favorite: boolean;
}
export interface AnimPresetList {
  items: AnimPreset[];
  total: number;
  categories: string[];
}

export interface TimelineCrossfade {
  id: string;
  project_id: string;
  timeline_id: string;
  /** N2-D — outgoing (earlier) and incoming (later) clip pair. */
  out_clip_id: string;
  in_clip_id: string;
  tl_start: number;
  tl_frames: number;
  curve: string;
  /** Read-time feasibility — false when the window detached. */
  satisfied: boolean;
  created_at: string;
}

export interface Timeline {
  id: string;
  project_id: string;
  name: string;
  description: string;
  fps_num: number;
  fps_den: number;
  status: string;
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface TimelineDetail extends Timeline {
  clips: TimelineClip[];
  tracks: TimelineTrack[];
  crossfades: TimelineCrossfade[];
  /** AVEP-3-I3 — persisted shot-level camera activations for this
   * timeline (shot_id null = timeline fallback). */
  camera_assignments: CameraAssignmentRow[];
  total_duration_s: number;
  undo_label: string | null;
  redo_label: string | null;
}

export interface TimelineRevision {
  revision: number;
  summary: string;
  created_at: string;
}

// ---------- A8 — filmmaking wizard (derived, read-only) ----------

export type WizardStageStatus = "done" | "ready" | "attention" | "blocked";

export interface WizardStage {
  id: string;
  index: number;
  label: string;
  required: boolean;
  status: WizardStageStatus;
  summary: string;
  counts: Record<string, unknown>;
  warnings: string[];
}

export interface WizardEntityRow {
  id: string;
  shot_id: string | null;
  state: string;           // planned|draft|simulated|generated|missing|failed|cancelled|stale
  has_result: boolean;
  result_asset_id: string | null;
  job_id: string | null;
  job_status: string | null;
  job_adapter: string | null;
  revision: number;
  status?: string;
}

export interface WizardPlanRow {
  id: string;
  timeline_id: string;
  name: string;
  status: string;
  applied: boolean;
  item_counts: Record<string, number>;
  items_total: number;
  revision: number;
  created_at: string | null;
}

export interface WizardJobRow {
  id: string;
  kind: string;
  adapter_id: string;
  status: string;
  message: string;
  gpu_index: number | null;
  reserved_vram_bytes: number | null;
  output_asset_id: string | null;
  created_at: string | null;
}

export interface WizardDerived {
  stages: WizardStage[];
  entities: { keyframes: WizardEntityRow[]; clips: WizardEntityRow[]; dialogue: WizardEntityRow[] };
  plans: WizardPlanRow[];
  jobs: WizardJobRow[];
  progress: Record<string, unknown> | null;
  legacy_first_film: boolean;
  warnings: string[];
  honesty: { all_simulated: boolean; counts: Record<string, number>; note: string };
  revision: number;
}

// ---------- B-3c — LoRA resolution preview (read-only) ----------

export interface LoraPreviewRequested {
  shape: "string" | "object" | "invalid";
  key?: unknown;
  strength?: unknown;
}

export interface LoraPreviewAdapter {
  key: string;
  version: string;
  role: "identity" | "style";
  strength: number;
  sha256: string;
  staged_name: string;
  base_family: string;
  base_model_key: string;
  base_model_sha256: string;
  bound_character_id: string | null;
}

export interface LoraPreview {
  accepted: boolean;
  errors: string[];
  prompt_errors: string[];
  requested: LoraPreviewRequested[];
  resolved: LoraPreviewAdapter[];
  hashes: {
    adapter_sha256: Record<string, string>;
    base_model_sha256: string | null;
    prompt_sha256: string | null;
    runtime_prompt_sha256: string | null;
    unavailable: string[];
  };
  est_vram_lora_overhead_bytes: number | null;
  context: {
    shot_id: string | null;
    keyframe_id: string | null;
    model_key: string | null;
    proposed_from_cast: boolean;
  };
  notes: string[];
}

export interface LoraPreviewRequest {
  model_key?: string;
  loras?: unknown[];
  shot_id?: string;
  keyframe_id?: string;
  prompt?: string;
  negative_prompt?: string;
}
