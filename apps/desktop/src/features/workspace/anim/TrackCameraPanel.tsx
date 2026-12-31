/** AVEP-4-I3 — tracking-camera inspector.
 *
 * The governed tracking-camera surface bound 1:1 to the selected
 * camera inside CameraPanel. A binding is a project-scoped
 * trackcamera/v1 row; every mutation rides trackcamera.ops (or
 * create/delete through the UCC preview → approval → commit path)
 * pinned by expected_binding_revision. An enabled binding on an
 * enabled camera renders in the FFmpeg export; live preview draws
 * without applying it — the live evaluation shown here is
 * deterministic authoring evaluation, never rendered output.
 *
 * Mutual exclusion: enabling refuses while the camera carries an
 * enabled camerafollow/v1 — one automatic camera-motion
 * contribution per camera.
 */

import { useEffect, useState } from "react";
import {
  listTracks, listTrackingCameras, trackcameraEvalAt,
} from "../../../api/client";
import type {
  CameraRow, CommandProposal, TimelineDetail,
  TrackCameraBindingRow, TrackCameraEvalOut, TrackingTrackRow,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";
import {
  bindingOpsPayload, commitBinding, createBindingPayload,
  deleteBindingPayload, previewBinding,
  TRACKCAMERA_MAX_TARGETS,
  type TrackCameraOp,
} from "./trackCameraBridge";

const PRESETS = [
  "center", "left_third", "right_third", "upper_third",
  "lower_third", "custom", "group_center", "safe",
] as const;
const AXES = ["both", "x", "y"] as const;
const LOSS_POLICIES = ["hold_last", "authored", "refuse"] as const;
const REV_POLICIES = ["report", "strict"] as const;
const HEADROOM_MODES = ["none", "fraction", "anchor"] as const;
const LEADROOM_MODES = ["none", "auto", "authored"] as const;

const fmt = (v: number | null | undefined): string =>
  v == null ? "—" : `${Math.round(v * 1000) / 1000}`;

/** Small labeled numeric field that commits a parsed finite value on
 * blur/Enter — never types a mutation per keystroke. */
function NumField({ label, value, onCommit, disabled, width,
                    step }: {
  label: string; value: number | null | undefined;
  onCommit: (v: number) => void; disabled: boolean;
  width?: string; step?: string;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const shown = draft ?? (value == null ? "" : String(
    Math.round(value * 1000) / 1000));
  return (
    <label className="text-muted">{label}
      <input value={shown} disabled={disabled}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => {
          if (draft == null) return;
          const v = Number(draft);
          setDraft(null);
          if (Number.isFinite(v)) onCommit(v);
        }}
        onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }}
        inputMode="decimal" step={step} aria-label={label}
        className={`mt-0.5 block ${width ?? "w-16"} rounded border
          border-line bg-panel px-1 py-0.5 disabled:opacity-40`} />
    </label>
  );
}

export function TrackCameraPanel({ cam, detail, tlFrame,
                                   busy, onChanged }: {
  cam: CameraRow;
  detail: TimelineDetail;
  /** Absolute timeline frame for live evaluation. */
  tlFrame: number;
  busy: boolean;
  onChanged: () => Promise<unknown> | void;
}) {
  const projectId = useApp((s) => s.currentProjectId) ?? "";
  const [bindings, setBindings] =
    useState<TrackCameraBindingRow[] | null>(null);
  const [tracks, setTracks] = useState<TrackingTrackRow[] | null>(null);
  /* The staged proposal pins the revision AT PREVIEW — applying a
   * stale proposal must refuse honestly (mask-panel convention),
   * never silently re-pin to a newer row. */
  const [confirmDel, setConfirmDel] = useState<
    { proposal: CommandProposal; revision: number } | null>(null);
  const [live, setLive] = useState<TrackCameraEvalOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [localBusy, setLocalBusy] = useState(false);
  const [addTrackId, setAddTrackId] = useState("");

  const binding = bindings?.find((b) => b.camera_id === cam.id) ?? null;
  const spec = binding?.spec ?? null;
  const dis = busy || localBusy;

  async function refresh() {
    if (!projectId) return;
    try {
      const [bs, ts] = await Promise.all(
        [listTrackingCameras(projectId), listTracks(projectId)]);
      setBindings(bs); setTracks(ts);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }
  useEffect(() => { void refresh(); }, [projectId]);

  /* Live deterministic evaluation at the playhead — the backend is
   * authoritative; this is authoring evaluation only. Disabled or
   * absent bindings still return the resolved document. */
  useEffect(() => {
    if (!projectId || !binding) { setLive(null); return; }
    let stale = false;
    const t = setTimeout(() => {
      trackcameraEvalAt(projectId, detail.id, tlFrame)
        .then((r) => {
          if (stale) return;
          setLive(r);
          /* The eval response carries the binding's CURRENT backend
           * revision — commits outside this panel (journal undo/redo,
           * an assistant apply) move it without remounting. Reconcile
           * on drift so previews/ops pin the live revision. */
          const backendRev = r?.binding?.revision;
          if (backendRev != null && binding
              && backendRev !== binding.revision) void refresh();
        })
        .catch(() => { if (!stale) setLive(null); });
    }, 120);
    return () => { stale = true; clearTimeout(t); };
  }, [projectId, detail.id, binding?.id, binding?.revision,
      binding?.enabled, tlFrame]);

  async function run(commit: () => Promise<unknown>): Promise<void> {
    setError(null); setLocalBusy(true);
    try {
      await commit();
      await Promise.all([refresh(), onChanged()]);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      void refresh();   // re-sync the pinned revision after a refusal
    } finally { setLocalBusy(false); }
  }

  /** Governed ops pinned by the binding's CURRENT revision. */
  const tcOps = (ops: TrackCameraOp[]) => {
    if (!binding) return Promise.resolve();
    return run(() => commitBinding(projectId, "trackcamera.ops",
      bindingOpsPayload({ bindingId: binding.id, ops,
        expectedBindingRevision: binding.revision })));
  };

  const trackName = (id: string): string => {
    const t = (tracks ?? []).find((x) => x.id === id);
    return t ? (t.name || t.id.slice(-6)) : id;
  };
  /** A track is bindable when it lives in this project (evaluation
   * decides availability — clip association, lane visibility and
   * range resolve at eval time). */
  const bindable = (tracks ?? []).filter(
    (t) => !(spec?.targets ?? []).some((x) => x.track_id === t.id));

  const ev = live?.evaluated ?? null;
  const liveTargets = new Map(
    (ev?.targets ?? []).map((t) => [t.track_id, t]));

  return (
    <div className="mt-3 rounded border border-line bg-panel p-2"
      data-testid="trackcamera-panel">
      <h4 className="text-[11px] font-semibold uppercase tracking-wide
        text-faint">
        Tracking camera
        <span className="ml-2 normal-case">
          trackcamera/v1 — tracked-observation pursuit (AVEP-4-I3)
        </span>
      </h4>
      <p className="mt-0.5 text-[10px] text-faint">
        The camera pursues tracked subjects — atomic-track/v1
        observations mapped into composition space. An enabled binding
        on an enabled camera renders in export; preview draws without
        applying it. Evaluation here is deterministic authoring
        evaluation, not rendered output.
      </p>

      {!binding ? (
        <div className="mt-1.5 flex items-center gap-2 text-[11px]">
          <button disabled={dis}
            onClick={() => void run(() => commitBinding(projectId,
              "trackcamera.create",
              createBindingPayload({ cameraId: cam.id })))}
            title="Create a disabled trackcamera/v1 binding on this camera"
            className="rounded bg-action px-2 py-0.5 text-ink
              disabled:opacity-40"
            data-testid="trackcamera-create">
            Create binding (disabled)
          </button>
          <span className="text-faint">
            one binding per camera — created disabled by convention;
            mutually exclusive with an enabled follow
          </span>
        </div>
      ) : spec && (
        <>
          {/* ── state row: enable / preset / loss policy / delete ── */}
          <div className="mt-1.5 flex flex-wrap items-end gap-2
            text-[11px]">
            <span className="text-muted"
              data-testid="trackcamera-state">
              <span className="text-teal">rev {binding.revision}</span>
              {" · "}{binding.enabled ? "enabled" : "disabled"}
              {" · "}{spec.composition.preset.replace("_", "-")}
              {binding.timeline_id
                ? ` · scoped ${binding.timeline_id.slice(-6)}`
                : " · all timelines"}
            </span>
            <button disabled={dis}
              onClick={() => void tcOps([
                { op: binding.enabled ? "tcam.disable" : "tcam.enable" }])}
              title={binding.enabled
                ? "Disable — committed but inert"
                : "Enable — with an enabled camera, export renders " +
                  "it; preview draws without applying. Refuses while " +
                  "an enabled follow exists on this camera."}
              className="rounded border border-line px-2 py-0.5
                text-muted hover:text-fg disabled:opacity-40"
              data-testid="trackcamera-enable-toggle">
              {binding.enabled ? "Disable" : "Enable"}
            </button>
            <label className="text-muted">Preset
              <select value={spec.composition.preset} disabled={dis}
                onChange={(e) => void tcOps([
                  { op: "tcam.preset", preset: e.target.value }])}
                aria-label="Composition preset"
                className="mt-0.5 block w-28 rounded border border-line
                  bg-panel px-1 py-0.5">
                {PRESETS.map((m) => (
                  <option key={m} value={m}>{m.replace("_", "-")}</option>))}
              </select>
            </label>
            <label className="text-muted">Loss
              <select value={spec.loss.policy} disabled={dis}
                onChange={(e) => void tcOps([
                  { op: "tcam.loss",
                    policy: e.target.value as
                      "hold_last" | "authored" | "refuse" }])}
                aria-label="Tracking-loss policy"
                title="hold_last — keep the last resolved position; authored — fall back to the authored camera; refuse — honest unavailable"
                className="mt-0.5 block w-28 rounded border
                  border-line bg-panel px-1 py-0.5">
                {LOSS_POLICIES.map((f) => (
                  <option key={f} value={f}>{f.replace("_", "-")}</option>))}
              </select>
            </label>
            <button disabled={dis}
              onClick={() => void tcOps([{ op: "tcam.reset" }])}
              title="Reset all spec fields to contract defaults (keeps targets)"
              className="rounded border border-line px-2 py-0.5
                text-muted hover:text-red-300 disabled:opacity-40">
              Reset spec
            </button>
            <button disabled={dis}
              onClick={async () => {
                setError(null); setLocalBusy(true);
                try {
                  setConfirmDel({ revision: binding.revision,
                    proposal: await previewBinding(projectId,
                      "trackcamera.delete",
                      deleteBindingPayload(binding.id,
                        binding.revision)) });
                } catch (e) {
                  setError(e instanceof Error ? e.message : String(e));
                } finally { setLocalBusy(false); }
              }}
              title="Preview deleting this binding"
              className="rounded border border-line px-2 py-0.5
                text-muted hover:text-red-300 disabled:opacity-40">
              Delete…
            </button>
          </div>

          {confirmDel && (
            <div className="mt-1.5 rounded border border-red-400/40
              bg-card p-2 text-[11px]"
              data-testid="trackcamera-delete-proposal">
              <p className="text-red-300">{confirmDel.proposal.summary}</p>
              {confirmDel.proposal.warnings.map((w, i) => (
                <p key={i} className="mt-0.5 text-amber-200">⚠ {w}</p>))}
              <div className="mt-1 flex gap-2">
                <button disabled={dis}
                  onClick={() => void run(async () => {
                    const rev = confirmDel.revision;
                    setConfirmDel(null);
                    await commitBinding(projectId, "trackcamera.delete",
                      deleteBindingPayload(binding.id, rev));
                  })}
                  className="rounded bg-red-500/80 px-2 py-0.5 text-ink
                    disabled:opacity-40">
                  Apply delete
                </button>
                <button onClick={() => setConfirmDel(null)}
                  className="rounded border border-line px-2 py-0.5
                    text-muted">
                  Cancel
                </button>
              </div>
            </div>
          )}

          {/* ── targets ── */}
          <div className="mt-2 text-[11px]" data-testid="trackcamera-targets">
            <span className="text-faint">
              Targets — atomic-track/v1 subjects, weighted + prioritized
              ({spec.targets.length} of {TRACKCAMERA_MAX_TARGETS} max)
            </span>
            {spec.targets.map((t) => {
              const lt = liveTargets.get(t.track_id);
              return (
                <div key={t.track_id}
                  className="mt-1 flex flex-wrap items-center gap-1.5">
                  <span className="font-mono text-muted"
                    title={`${t.track_id}${t.clip_id
                      ? ` → ${t.clip_id}` : ""}${
                      lt && !lt.valid ? ` — ${lt.state}` : ""}`}>
                    {trackName(t.track_id)}
                    {lt && (
                      <span className={lt.valid ? "text-teal"
                                        : "text-amber-200"}>
                        {lt.valid ? " ●" : " ◌"}
                      </span>
                    )}
                    {t.track_revision != null && (
                      <span className="text-faint">
                        {` r${t.track_revision}`}
                      </span>
                    )}
                  </span>
                  <NumField label="w" value={t.weight} disabled={dis}
                    width="w-14"
                    onCommit={(v) => void tcOps([
                      { op: "tcam.target.weight",
                        track_id: t.track_id, weight: v }])} />
                  <NumField label="pri" value={t.priority} disabled={dis}
                    width="w-12"
                    onCommit={(v) => void tcOps([
                      { op: "tcam.target.priority",
                        track_id: t.track_id, priority: Math.round(v) }])} />
                  <label className="flex items-center gap-1 text-muted"
                    title="Required — an unresolvable required target applies the loss policy; optional targets are dropped from the centroid">
                    <input type="checkbox" checked={t.required}
                      disabled={dis}
                      onChange={(e) => void tcOps([
                        { op: "tcam.target.required",
                          track_id: t.track_id,
                          required: e.target.checked }])}
                      aria-label={`required for ${t.track_id}`} />
                    req
                  </label>
                  <NumField label="au" value={t.anchor.u} disabled={dis}
                    width="w-12" step="0.05"
                    onCommit={(v) => void tcOps([
                      { op: "tcam.target.anchor",
                        track_id: t.track_id, u: v,
                        v: t.anchor.v }])} />
                  <NumField label="av" value={t.anchor.v} disabled={dis}
                    width="w-12" step="0.05"
                    onCommit={(v) => void tcOps([
                      { op: "tcam.target.anchor",
                        track_id: t.track_id, u: t.anchor.u, v }])} />
                  <button disabled={dis}
                    onClick={() => void tcOps([
                      { op: "tcam.target.repin",
                        track_id: t.track_id }])}
                    title="Pin the target's declared track revision to the track's current revision"
                    className="rounded border border-line px-1.5 py-0.5
                      text-muted hover:text-teal disabled:opacity-40">
                    repin
                  </button>
                  <button disabled={dis}
                    onClick={() => void tcOps([
                      { op: "tcam.target.remove",
                        track_id: t.track_id }])}
                    title="Remove this target"
                    className="rounded border border-line px-1.5 py-0.5
                      text-muted hover:text-red-300 disabled:opacity-40">
                    ✕
                  </button>
                </div>
              );
            })}
            <div className="mt-1 flex items-center gap-1.5">
              <select value={addTrackId} disabled={dis}
                onChange={(e) => setAddTrackId(e.target.value)}
                aria-label="Add target track"
                className="w-44 rounded border border-line bg-panel
                  px-1 py-0.5">
                <option value="">— add a track target —</option>
                {bindable.map((t) => (
                  <option key={t.id} value={t.id}>
                    {trackName(t.id)}
                  </option>))}
              </select>
              <button disabled={dis || !addTrackId}
                onClick={() => void tcOps([
                  { op: "tcam.target.add", track_id: addTrackId }])
                    .then(() => setAddTrackId(""))}
                className="rounded border border-line px-2 py-0.5
                  text-muted hover:text-teal disabled:opacity-40"
                data-testid="trackcamera-target-add">
                Add
              </button>
            </div>
          </div>

          {/* ── composition ── */}
          <div className="mt-2 flex flex-wrap items-end gap-2
            text-[11px]" data-testid="trackcamera-composition">
            <span className="w-full text-faint">
              Composition — anchor (u {fmt(spec.composition.anchor_u)},
              v {fmt(spec.composition.anchor_v)}) + headroom / lead room
              / safe margins / strength
            </span>
            <NumField label="au" value={spec.composition.anchor_u}
              disabled={dis} width="w-12" step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.anchor", u: v,
                  v: spec.composition.anchor_v }])} />
            <NumField label="av" value={spec.composition.anchor_v}
              disabled={dis} width="w-12" step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.anchor", u: spec.composition.anchor_u,
                  v }])} />
            <NumField label="off x" value={spec.composition.offset_x}
              disabled={dis}
              onCommit={(v) => void tcOps([
                { op: "tcam.offset", x: v }])} />
            <NumField label="off y" value={spec.composition.offset_y}
              disabled={dis}
              onCommit={(v) => void tcOps([
                { op: "tcam.offset", y: v }])} />
            <label className="text-muted">headroom
              <select value={spec.composition.headroom.mode}
                disabled={dis}
                onChange={(e) => {
                  const m = e.target.value;
                  /* contract: mode≠'none' requires fraction>0 — commit
                   * the pair jointly so the intermediate spec always
                   * validates. */
                  void tcOps([{ op: "tcam.headroom", mode: m,
                    fraction: m === "none" ? 0
                      : (spec.composition.headroom.fraction || 0.15) }]);
                }}
                aria-label="Headroom mode"
                className="mt-0.5 block w-20 rounded border
                  border-line bg-panel px-1 py-0.5">
                {HEADROOM_MODES.map((m) => (
                  <option key={m} value={m}>{m}</option>))}
              </select>
            </label>
            <NumField label="hr frac"
              value={spec.composition.headroom.fraction}
              disabled={dis || spec.composition.headroom.mode === "none"}
              width="w-12" step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.headroom",
                  mode: spec.composition.headroom.mode,
                  fraction: v }])} />
            <label className="text-muted">lead
              <select value={spec.composition.lead_room.mode}
                disabled={dis}
                onChange={(e) => {
                  const m = e.target.value;
                  /* same joint invariant; 'authored' additionally
                   * needs an explicit direction. */
                  void tcOps([{ op: "tcam.leadroom", mode: m,
                    fraction: m === "none" ? 0
                      : (spec.composition.lead_room.fraction || 0.15),
                    ...(m === "authored"
                      ? { direction:
                            spec.composition.lead_room.direction
                            ?? [1, 0] }
                      : {}) }]);
                }}
                aria-label="Lead-room mode"
                className="mt-0.5 block w-20 rounded border
                  border-line bg-panel px-1 py-0.5">
                {LEADROOM_MODES.map((m) => (
                  <option key={m} value={m}>{m}</option>))}
              </select>
            </label>
            <NumField label="lr frac"
              value={spec.composition.lead_room.fraction}
              disabled={dis || spec.composition.lead_room.mode === "none"}
              width="w-12" step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.leadroom",
                  mode: spec.composition.lead_room.mode,
                  fraction: v }])} />
            <NumField label="margin x" value={spec.composition.safe_margin_x}
              disabled={dis} width="w-12" step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.safe_margins", x: v,
                  y: spec.composition.safe_margin_y }])} />
            <NumField label="margin y" value={spec.composition.safe_margin_y}
              disabled={dis} width="w-12" step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.safe_margins",
                  x: spec.composition.safe_margin_x, y: v }])} />
            <NumField label="strength" value={spec.composition.strength}
              disabled={dis} width="w-14" step="0.1"
              onCommit={(v) => void tcOps([
                { op: "tcam.strength", strength: v }])} />
          </div>

          {/* ── pursuit tuning ── */}
          <div className="mt-2 flex flex-wrap items-end gap-3
            text-[11px]" data-testid="trackcamera-tuning">
            <NumField label="tau s" value={spec.smoothing.tau_seconds}
              disabled={dis} step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.smooth", tau_seconds: v }])} />
            <NumField label="dz w" value={spec.smoothing.dead_zone_w}
              disabled={dis} step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.deadzone", w: v,
                  h: spec.smoothing.dead_zone_h }])} />
            <NumField label="dz h" value={spec.smoothing.dead_zone_h}
              disabled={dis} step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.deadzone",
                  w: spec.smoothing.dead_zone_w, h: v }])} />
            <NumField label="damping" value={spec.smoothing.damping}
              disabled={dis} step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.damping", damping: v }])} />
            <NumField label="max v" value={spec.smoothing.max_speed}
              disabled={dis}
              onCommit={(v) => void tcOps([
                { op: "tcam.motion", max_speed: v }])} />
            <NumField label="max a" value={spec.smoothing.max_accel}
              disabled={dis}
              onCommit={(v) => void tcOps([
                { op: "tcam.motion", max_accel: v }])} />
            <label className="text-muted">Axes
              <select value={spec.smoothing.axes} disabled={dis}
                onChange={(e) => void tcOps([
                  { op: "tcam.axes",
                    axes: e.target.value as "both" | "x" | "y" }])}
                aria-label="Pursuit axes"
                className="mt-0.5 block w-16 rounded border
                  border-line bg-panel px-1 py-0.5">
                {AXES.map((a) => (
                  <option key={a} value={a}>{a}</option>))}
              </select>
            </label>
          </div>

          {/* ── adaptive zoom ── */}
          <div className="mt-2 flex flex-wrap items-end gap-3
            text-[11px]" data-testid="trackcamera-zoom">
            <label className="flex items-center gap-1 text-muted">
              <input type="checkbox"
                checked={spec.zoom.enabled} disabled={dis}
                onChange={(e) => void tcOps([
                  { op: "tcam.zoom", enabled: e.target.checked }])}
                aria-label="Adaptive zoom" />
              adaptive zoom
            </label>
            <NumField label="occup" value={spec.zoom.occupancy}
              disabled={dis || !spec.zoom.enabled} step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.zoom", occupancy: v }])} />
            <NumField label="padding" value={spec.zoom.padding}
              disabled={dis || !spec.zoom.enabled} step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.zoom", padding: v }])} />
            <NumField label="min z" value={spec.zoom.min_zoom}
              disabled={dis || !spec.zoom.enabled}
              onCommit={(v) => void tcOps([
                { op: "tcam.zoom", min_zoom: v }])} />
            <NumField label="max z" value={spec.zoom.max_zoom}
              disabled={dis || !spec.zoom.enabled}
              onCommit={(v) => void tcOps([
                { op: "tcam.zoom", max_zoom: v }])} />
            <NumField label="zoom τ" value={spec.zoom.tau_seconds}
              disabled={dis || !spec.zoom.enabled} step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.zoom", tau_seconds: v }])} />
            <NumField label="z dz" value={spec.zoom.dead_zone}
              disabled={dis || !spec.zoom.enabled} step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.zoom", dead_zone: v }])} />
          </div>

          {/* ── confidence + loss detail ── */}
          <div className="mt-2 flex flex-wrap items-end gap-3
            text-[11px]" data-testid="trackcamera-confidence">
            <NumField label="conf ≥" value={spec.confidence.min}
              disabled={dis} step="0.05"
              onCommit={(v) => void tcOps([
                { op: "tcam.confidence", min: v }])} />
            <NumField label="hold f" value={spec.loss.hold_max_frames}
              disabled={dis || spec.loss.policy !== "hold_last"}
              onCommit={(v) => void tcOps([
                { op: "tcam.loss", hold_max_frames: Math.round(v) }])} />
            <NumField label="reacq f" value={spec.loss.reacquire_frames}
              disabled={dis}
              onCommit={(v) => void tcOps([
                { op: "tcam.loss", reacquire_frames: Math.round(v) }])} />
            <NumField label="min tgt" value={spec.loss.min_valid_targets}
              disabled={dis} width="w-12"
              onCommit={(v) => void tcOps([
                { op: "tcam.loss",
                  min_valid_targets: Math.round(v) }])} />
            <label className="text-muted">rev drift
              <select value={spec.loss.revision_policy} disabled={dis}
                onChange={(e) => void tcOps([
                  { op: "tcam.revision_policy",
                    policy: e.target.value as
                      "report" | "strict" }])}
                aria-label="Track revision-drift policy"
                title="report — disclose drift; hold — held contribution; refuse — honest refusal"
                className="mt-0.5 block w-20 rounded border
                  border-line bg-panel px-1 py-0.5">
                {REV_POLICIES.map((f) => (
                  <option key={f} value={f}>{f}</option>))}
              </select>
            </label>
          </div>

          {/* ── window + override ── */}
          <div className="mt-2 flex flex-wrap items-end gap-3
            text-[11px]" data-testid="trackcamera-window">
            <NumField label="from f" value={spec.window.from_frame}
              disabled={dis}
              onCommit={(v) => void tcOps([
                { op: "tcam.window",
                  from_frame: Math.round(v) }])} />
            <NumField label="to f" value={spec.window.to_frame}
              disabled={dis}
              onCommit={(v) => void tcOps([
                { op: "tcam.window",
                  to_frame: Math.round(v) }])} />
            <label className="flex items-center gap-1 text-muted"
              title="Manual override — composes dx/dy/zoom on top of the evaluated pursuit (existing camera channels, precedence order §12)">
              <input type="checkbox" checked={spec.override.enabled}
                disabled={dis}
                onChange={(e) => void tcOps([
                  { op: "tcam.override",
                    enabled: e.target.checked }])}
                aria-label="Tracking-camera override" />
              override
            </label>
            <NumField label="dx" value={spec.override.dx}
              disabled={dis || !spec.override.enabled}
              onCommit={(v) => void tcOps([
                { op: "tcam.override", dx: v }])} />
            <NumField label="dy" value={spec.override.dy}
              disabled={dis || !spec.override.enabled}
              onCommit={(v) => void tcOps([
                { op: "tcam.override", dy: v }])} />
            <NumField label="zoom ×" value={spec.override.zoom_scale}
              disabled={dis || !spec.override.enabled}
              onCommit={(v) => void tcOps([
                { op: "tcam.override", zoom_scale: v }])} />
            <label className="flex items-center gap-1 text-muted"
              title="Contribution gate — keeps the override while zeroing the tracking contribution (authored passthrough)">
              <input type="checkbox"
                checked={spec.override.contribution_enabled}
                disabled={dis || !spec.override.enabled}
                onChange={(e) => void tcOps([
                  { op: "tcam.override",
                    contribution_enabled: e.target.checked }])}
                aria-label="Tracking contribution enabled" />
              contrib
            </label>
          </div>

          {/* ── live authoring evaluation at the playhead ── */}
          <div className="mt-2 rounded border border-line bg-card p-1.5
            text-[11px]" data-testid="trackcamera-eval">
            <span className="text-faint">
              Evaluated @tl {tlFrame} — deterministic reconstruction
            </span>
            {!ev ? (
              <p className="text-faint">
                {binding.enabled
                  ? (live?.resolution?.camera_id
                     ? "no evaluation at this frame"
                     : "no active camera resolves at this frame")
                  : "disabled — evaluation is inert"}
              </p>
            ) : (
              <p className="font-mono text-muted"
                data-testid="trackcamera-eval-status">
                {ev.status}
                {(ev.status === "resolved" || ev.status === "held") && (
                  <>
                    {" · offset ("}{fmt(ev.offset?.[0])}
                    {", "}{fmt(ev.offset?.[1])}{")"}
                    {" · zoom "}{fmt(ev.zoom)}
                    {" · targets "}
                    {ev.targets.filter((t) => t.valid).length}
                    {"/"}{ev.targets.length}
                    {ev.flags.constrained !== "none" && (
                      <span className="text-amber-200">
                        {" · "}{ev.flags.constrained}
                      </span>
                    )}
                    {ev.flags.held && (
                      <span className="text-amber-200"> · held</span>)}
                    {ev.flags.reacquiring && (
                      <span className="text-teal"> · reacquiring</span>)}
                    {ev.flags.point_only && (
                      <span className="text-faint"> · point-only</span>)}
                  </>
                )}
                {(ev.status === "refused" || ev.status === "stale"
                    || ev.status === "unavailable") && ev.reason && (
                  <span className="text-amber-200"> — {ev.reason}</span>)}
                {ev.status === "out_of_scope" && (
                  <span className="text-faint"> — outside the declared
                    window or scoped to another timeline</span>)}
                {ev.diagnostics.truncated && (
                  <span className="text-amber-200"> · window bounded</span>)}
              </p>
            )}
          </div>
        </>
      )}

      {bindings != null && !binding && (
        <p className="mt-1.5 text-[10px] text-faint">
          This camera has no tracking-camera binding — create one to
          author tracked-subject pursuit.
        </p>
      )}
      {error && (
        <p className="mt-1.5 text-[11px] text-red-300"
          role="alert" data-testid="trackcamera-error">{error}</p>)}
    </div>
  );
}
