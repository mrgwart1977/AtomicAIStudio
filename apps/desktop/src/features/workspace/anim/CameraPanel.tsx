/** AVEP-3-I3 — professional virtual-camera surface.
 *
 * The governed camera panel shared by the workspaces (Animation hosts
 * the full controls; Guided Edit + Professional render the shared
 * CameraBadge + CameraAssignChip). Camera = a project-scoped
 * cameraspec/v1 library row plus timeline assignments (per-shot
 * override + timeline fallback). Every mutation rides UCC
 * preview → approval → commit — nothing here mutates rows directly.
 * A committed ENABLED camera renders in the FFmpeg export; live
 * preview draws without applying it (preview-side camera composition
 * is out of scope) — surfaced, never hidden; the viewport is
 * schematic.
 */

import { useEffect, useMemo, useState } from "react";
import {
  listCameras, listSpatialPaths,
} from "../../../api/client";
import type {
  CameraRow, CommandProposal, SpatialPathRow, TimelineClip,
  TimelineDetail,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";
import {
  assignCameraPayload, cameraOpsPayload, commitCamera,
  createCameraPayload, deleteCameraPayload, duplicateCameraPayload,
  previewCamera, unassignCameraPayload, updateCameraPayload,
  type CameraOp,
} from "./cameraBridge";
import {
  CAMERA_PARAM_ORDER, CAMERA_PARAMS, evalCamera, NEUTRAL_PARAMS,
} from "./cameraEval";
import { parsePathGeometry, type SpatialPathDoc } from "./spatialEval";
import {
  framingPreset, FRAMING_PRESET_IDS, motionRecipe,
} from "./camera/cameraPresets";
import { CameraViewport } from "./camera/CameraViewport";
import { FollowPanel } from "./FollowPanel";
import { TrackCameraPanel } from "./TrackCameraPanel";

const PARAM_LABEL: Record<string, string> = {
  cx: "cx", cy: "cy", zoom: "zoom", rotation_deg: "rot°",
  anchor_x: "anchor x", anchor_y: "anchor y",
};

/** Shared status chip — Guided Edit + Professional render this so the
 * resolved camera state is honest on every surface that reads the
 * shared timeline model. An enabled committed camera announces that
 * preview draws without applying it — export renders it — rather
 * than implying rendered output. */
export function CameraBadge({ clip }: { clip: TimelineClip }) {
  const cam = clip.camera?.camera ?? null;
  if (!cam) return null;
  return (
    <span
      data-testid="camera-badge"
      title={cam.enabled
        ? `Camera '${cam.name}' assigned and enabled — preview draws ` +
          "without applying it; export renders the camera"
        : `Camera '${cam.name}' assigned (disabled — inert)`}
      className={cam.enabled ? "text-amber-300" : "text-faint"}>
      {cam.enabled ? "◉ camera·preview-off" : "◉ camera·off"}
    </span>
  );
}

/** Shared follow-status chip — Guided Edit + Professional render this
 * so the resolved follow state is honest on every surface that reads
 * the shared timeline model. An enabled follow on an enabled camera
 * announces that preview draws without applying it — export renders
 * it — rather than implying rendered pursuit output. */
export function FollowBadge({ clip }: { clip: TimelineClip }) {
  const fol = clip.camera?.follow ?? null;
  const camEnabled = clip.camera?.camera?.enabled ?? false;
  if (!fol) return null;
  const live = fol.enabled && camEnabled;
  return (
    <span
      data-testid="follow-badge"
      title={live
        ? `Follow '${fol.id.slice(-6)}' enabled on an enabled camera — ` +
          "preview draws without applying it; export renders the " +
          "follow"
        : `Follow bound to the resolved camera (${fol.enabled
          ? "enabled, camera disabled — inert" : "disabled — inert"})`}
      className={live ? "text-amber-300" : "text-faint"}>
      {live ? "➤ follow·preview-off" : "➤ follow·off"}
    </span>
  );
}

/** Shared tracking-camera status chip — Guided Edit + Professional
 * render this so the resolved binding state is honest on every
 * surface that reads the shared timeline model. An enabled binding
 * on an enabled camera announces that preview draws without
 * applying it — export renders it — rather than implying rendered
 * pursuit output. */
export function TrackCamBadge({ clip }: { clip: TimelineClip }) {
  const tc = clip.camera?.trackcamera ?? null;
  const camEnabled = clip.camera?.camera?.enabled ?? false;
  if (!tc) return null;
  const live = tc.enabled && camEnabled;
  return (
    <span
      data-testid="trackcamera-badge"
      title={live
        ? `Tracking camera '${tc.id.slice(-6)}' enabled on an ` +
          "enabled camera — preview draws without applying it; " +
          "export renders the tracked pursuit"
        : `Tracking-camera binding on the resolved camera (${
          tc.enabled ? "enabled, camera disabled — inert"
                     : "disabled — inert"})`}
      className={live ? "text-amber-300" : "text-faint"}>
      {live ? "◎ trackcam·preview-off" : "◎ trackcam·off"}
    </span>
  );
}

/** Shot-scope chip for the selected clip — discloses WHICH scope its
 * camera resolves from (shot assignment vs timeline fallback). */
export function CameraScopeChip({ clip }: { clip: TimelineClip }) {
  const st = clip.camera;
  if (!st?.assignment) return null;
  return (
    <span className="text-faint" data-testid="camera-scope-chip"
      title={st.source === "shot"
        ? "Shot-scoped camera assignment"
        : "Timeline fallback camera"}>
      ◉ {st.source === "shot" ? "shot" : "fallback"}
    </span>
  );
}

export function CameraPanel({ clip, detail, clipLocal, busy,
                              onChanged }: {
  clip: TimelineClip;
  detail: TimelineDetail;
  clipLocal: number;
  busy: boolean;
  onChanged: () => Promise<unknown> | void;
}) {
  const projectId = useApp((s) => s.currentProjectId) ?? "";
  const compW = useApp((s) => s.currentProject()?.width) || 1920;
  const compH = useApp((s) => s.currentProject()?.height) || 1080;
  const [cameras, setCameras] = useState<CameraRow[] | null>(null);
  const [paths, setPaths] = useState<SpatialPathRow[] | null>(null);
  const [selId, setSelId] = useState("");
  const [newName, setNewName] = useState("");
  const [nameDraft, setNameDraft] = useState("");
  const [statics, setStatics] = useState<Record<string, string>>({});
  const [confirmDel, setConfirmDel] =
    useState<CommandProposal | null>(null);
  const [pathSel, setPathSel] = useState("");
  const [issue, setIssue] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [localBusy, setLocalBusy] = useState(false);
  const [recipeFrames, setRecipeFrames] = useState("");

  const cam = cameras?.find((c) => c.id === selId) ?? null;
  const spec = cam?.spec ?? null;
  const pathDoc: SpatialPathDoc | null = useMemo(() => {
    const pid = spec?.path?.path_id;
    const row = pid ? paths?.find((p) => p.id === pid) : null;
    if (!row) return null;
    try { return parsePathGeometry(row.geometry); }
    catch { return null; }
  }, [spec, paths]);
  const dis = busy || localBusy;

  async function refresh() {
    if (!projectId) return;
    try {
      const [cs, ps] = await Promise.all(
        [listCameras(projectId), listSpatialPaths(projectId)]);
      setCameras(cs); setPaths(ps);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }
  useEffect(() => { void refresh(); }, [projectId]);
  useEffect(() => { setNameDraft(cam?.name ?? ""); }, [cam?.id]);

  async function run(commit: () => Promise<unknown>): Promise<void> {
    setError(null); setLocalBusy(true);
    try {
      await commit();
      await Promise.all([refresh(), onChanged()]);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      /* a governed refusal (e.g. stale expected_camera_revision) must
       * re-sync the pinned row — otherwise every later commit pins
       * the same stale view and keeps refusing. */
      void refresh();
    } finally { setLocalBusy(false); }
  }

  /** Governed ops commit pinned by the camera's CURRENT revision —
   * a stale view 422s honestly instead of overwriting. */
  const camOps = (ops: CameraOp[]) => {
    if (!cam) return Promise.resolve();
    return run(() => commitCamera(projectId, "camera.ops",
      cameraOpsPayload({ cameraId: cam.id, ops,
        expectedCameraRevision: cam.revision })));
  };

  const assignments = detail.camera_assignments ?? [];
  const shotAssignment = clip.shot_id
    ? assignments.find((a) => a.shot_id === clip.shot_id) ?? null : null;
  const fallback = assignments.find((a) => a.shot_id === null) ?? null;
  const camName = (id: string) =>
    cameras?.find((c) => c.id === id)?.name ?? id;

  const evaluated = useMemo(() => {
    if (!spec) return null;
    try { return evalCamera(spec, clipLocal, pathDoc); }
    catch { return null; }
  }, [spec, clipLocal, pathDoc]);

  return (
    <section className="mt-3 rounded border border-line bg-card p-3"
      data-testid="camera-panel">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-faint">
        Virtual camera
        <span className="ml-2 normal-case text-faint">
          2D composition-space camera (AVEP-3-I3)
        </span>
      </h3>
      <p className="mt-1 text-[10px] text-faint">
        Honest 2D framing — translation, zoom and roll in composition
        space; not perspective, depth of field or 3D parallax. An
        enabled committed camera renders in export — preview draws
        without applying it; the viewport is schematic.
      </p>
      {cam?.enabled && (
        <p className="mt-1.5 rounded border border-amber-400/40
          bg-amber-400/10 px-2 py-1 text-[11px] text-amber-200"
          data-testid="camera-refusal-note">
          '{cam.name}' is enabled — the FFmpeg export renders it; live
          preview draws without applying the camera. The committed
          camera is never silently omitted.
        </p>
      )}

      {/* ── camera library (project entity commands) ─────────── */}
      <div className="mt-2 flex flex-wrap items-end gap-2 text-[11px]">
        <label className="text-muted">Camera
          <select value={selId}
            onChange={(e) => setSelId(e.target.value)}
            aria-label="Camera"
            className="mt-0.5 block w-44 rounded border border-line
              bg-panel px-1 py-0.5">
            <option value="">— choose a camera —</option>
            {(cameras ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}{c.enabled ? "" : " (off)"} · rev {c.revision}
              </option>
            ))}
          </select>
        </label>
        <label className="text-muted">New camera
          <input value={newName}
            onChange={(e) => setNewName(e.target.value)}
            aria-label="New camera name"
            className="mt-0.5 block w-32 rounded border border-line
              bg-panel px-1 py-0.5" />
        </label>
        <button disabled={dis || !newName.trim()}
          onClick={() => void run(async () => {
            await commitCamera(projectId, "camera.create",
              createCameraPayload({ name: newName.trim() }));
            setNewName("");
          })}
          title="Create a neutral cameraspec/v1 row"
          className="rounded bg-action px-2 py-0.5 text-ink
            disabled:opacity-40">
          Create
        </button>
        {cam && (
          <>
            <button disabled={dis}
              onClick={() => void run(() => commitCamera(projectId,
                "camera.duplicate",
                duplicateCameraPayload(cam.id,
                  `${cam.name} copy`)))}
              title="Independent copy — new id, independent spec"
              className="rounded border border-line px-2 py-0.5 text-muted
                hover:text-fg disabled:opacity-40">
              Duplicate
            </button>
            <button disabled={dis}
              onClick={async () => {
                setError(null); setLocalBusy(true);
                try {
                  setConfirmDel(await previewCamera(projectId,
                    "camera.delete",
                    deleteCameraPayload(cam.id, cam.revision)));
                } catch (e) {
                  setError(e instanceof Error ? e.message : String(e));
                } finally { setLocalBusy(false); }
              }}
              title="Preview deleting this camera (refuses while assigned)"
              className="rounded border border-line px-2 py-0.5 text-muted
                hover:text-red-300 disabled:opacity-40">
              Delete…
            </button>
          </>
        )}
      </div>

      {confirmDel && (
        <div className="mt-2 rounded border border-red-400/40 bg-panel p-2
          text-[11px]" data-testid="camera-delete-proposal">
          <p className="text-red-300">{confirmDel.summary}</p>
          {confirmDel.warnings.map((w, i) => (
            <p key={i} className="mt-0.5 text-amber-200">⚠ {w}</p>
          ))}
          <div className="mt-1.5 flex gap-2">
            <button disabled={dis}
              onClick={() => void run(async () => {
                setConfirmDel(null);
                await commitCamera(projectId, "camera.delete",
                  deleteCameraPayload(cam!.id, cam!.revision));
                setSelId("");
              })}
              className="rounded bg-red-500/80 px-2 py-0.5 text-ink
                disabled:opacity-40">
              Apply delete
            </button>
            <button onClick={() => setConfirmDel(null)}
              className="rounded border border-line px-2 py-0.5 text-muted">
              Cancel
            </button>
          </div>
        </div>
      )}

      {cam && spec && (
        <>
          {/* ── name / enable ── */}
          <div className="mt-2 flex flex-wrap items-end gap-2 text-[11px]">
            <label className="text-muted">Name
              <input value={nameDraft}
                onChange={(e) => setNameDraft(e.target.value)}
                onBlur={() => {
                  const n = nameDraft.trim();
                  if (n && n !== cam.name) {
                    void run(() => commitCamera(projectId,
                      "camera.update",
                      updateCameraPayload({
                        cameraId: cam.id, name: n,
                        expectedCameraRevision: cam.revision })));
                  }
                }}
                aria-label="Camera name"
                className="mt-0.5 block w-36 rounded border border-line
                  bg-panel px-1 py-0.5" />
            </label>
            <button disabled={dis}
              onClick={() => void run(() => commitCamera(projectId,
                "camera.update",
                updateCameraPayload({
                  cameraId: cam.id, enabled: !cam.enabled,
                  expectedCameraRevision: cam.revision })))}
              title={cam.enabled
                ? "Disable — the camera stays committed but inert"
                : "Enable — export renders it; preview draws without applying"}
              className="rounded border border-line px-2 py-0.5 text-muted
                hover:text-fg disabled:opacity-40"
              data-testid="camera-enable-toggle">
              {cam.enabled ? "Disable" : "Enable"}
            </button>
            <button disabled={dis}
              onClick={() => void camOps([
                { op: "cam.reset", clear_keys: true,
                  reset_statics: true }])}
              title="Reset all six params to neutral — clears keys + statics"
              className="rounded border border-line px-2 py-0.5 text-muted
                hover:text-red-300 disabled:opacity-40">
              Reset to neutral
            </button>
          </div>

          {/* ── numeric inspector — one row per canonical param ── */}
          <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5
            text-[11px]" data-testid="camera-inspector">
            {CAMERA_PARAM_ORDER.map((p) => {
              const ch = spec.channels[p];
              const keyed = (ch?.keys?.length ?? 0) > 0;
              const current = statics[p] ?? "";
              const evalV = evaluated?.params[p];
              return (
                <div key={p} className="flex items-center gap-1.5">
                  <span className="w-14 text-muted font-mono"
                    title={`${p} — default ${NEUTRAL_PARAMS[p]}, bounds ` +
                      `[${CAMERA_PARAMS[p][1]}, ${CAMERA_PARAMS[p][2]}]`}>
                    {PARAM_LABEL[p]}
                  </span>
                  <input value={current}
                    onChange={(e) => setStatics(
                      (s) => ({ ...s, [p]: e.target.value }))}
                    placeholder={ch?.static_value != null
                      ? String(ch.static_value)
                      : String(NEUTRAL_PARAMS[p])}
                    inputMode="decimal" aria-label={`camera ${p}`}
                    className="w-20 rounded border border-line bg-panel
                      px-1 py-0.5" />
                  <button disabled={dis || current === ""}
                    onClick={() => {
                      const v = Number(current);
                      if (!Number.isFinite(v)) {
                        setIssue(`'${p}' value '${current}' is not a ` +
                          "number — nothing committed");
                        return;
                      }
                      void camOps([{ op: "cam.static", param: p,
                                     value: v }]).then(
                        () => setStatics((s) => ({ ...s, [p]: "" })));
                    }}
                    title="Commit as the static value (the evaluated
                      default while no keys exist)"
                    className="rounded border border-line px-1.5 py-0.5
                      text-muted hover:text-fg disabled:opacity-40">
                    Set
                  </button>
                  <button disabled={dis || current === ""}
                    onClick={() => {
                      const v = Number(current);
                      if (!Number.isFinite(v)) {
                        setIssue(`'${p}' value '${current}' is not a ` +
                          "number — nothing committed");
                        return;
                      }
                      void camOps([{ op: "key.set", param: p,
                        frame: Math.max(0, Math.round(clipLocal)),
                        value: v }]).then(
                        () => setStatics((s) => ({ ...s, [p]: "" })));
                    }}
                    title="Key this value at the playhead frame
                      (clip-local)"
                    className="rounded border border-line px-1.5 py-0.5
                      text-muted hover:text-teal disabled:opacity-40">
                    Key
                  </button>
                  <span className="text-faint font-mono"
                    title={keyed
                      ? `${ch!.keys.length} key(s) — evaluated at the ` +
                        "playhead"
                      : "static channel — evaluated at the playhead"}>
                    {keyed ? `◆${ch!.keys.length}` : "·"}
                    {" "}{evalV !== undefined
                      ? Math.round(evalV * 1000) / 1000 : "—"}
                  </span>
                </div>
              );
            })}
          </div>

          {/* ── schematic viewport + gestures ── */}
          <div className="mt-2">
            <CameraViewport camera={cam} compW={compW} compH={compH}
              frame={Math.max(0, Math.round(clipLocal))}
              pathDoc={pathDoc} busy={dis}
              onCommit={camOps}
              onIssue={setIssue} />
          </div>

          {/* ── framing presets (composition templates) ── */}
          <div className="mt-2 flex flex-wrap items-center gap-1.5
            text-[11px]" data-testid="camera-presets">
            <span className="text-faint">Framing</span>
            {FRAMING_PRESET_IDS.map((id) => {
              const p = framingPreset(id, compW, compH)!;
              return (
                <button key={id} disabled={dis}
                  onClick={() => void camOps(
                    (Object.entries(p.statics) as [string, number][])
                      .map(([param, value]) =>
                        ({ op: "cam.static", param,
                           value }) as CameraOp))}
                  title={p.note}
                  className="rounded border border-line px-1.5 py-0.5
                    text-muted hover:text-teal disabled:opacity-40">
                  {p.label}
                </button>
              );
            })}
          </div>

          {/* ── authored-motion recipes ── */}
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5
            text-[11px]" data-testid="camera-recipes">
            <span className="text-faint">Motion</span>
            <input value={recipeFrames}
              onChange={(e) => setRecipeFrames(e.target.value)}
              placeholder={`span f (e.g. ${Math.max(0, Math.round(clipLocal))}→${Math.max(0, Math.round(clipLocal)) + 24})`}
              aria-label="Recipe frame span"
              className="w-28 rounded border border-line bg-panel
                px-1 py-0.5" />
            {(["push_in", "pull_out", "pan_left", "pan_right",
               "pan_up", "pan_down", "roll_cw"] as const).map((id) => (
              <button key={id} disabled={dis}
                onClick={() => {
                  const m = recipeFrames.match(/(\d+)\s*(?:→|->|-|\.\.)\s*(\d+)/);
                  const f0 = m ? Number(m[1])
                    : Math.max(0, Math.round(clipLocal));
                  const f1 = m ? Number(m[2]) : f0 + 24;
                  const r = motionRecipe(id, compW, compH, f0, f1);
                  if (!r) {
                    setIssue(`recipe '${id}' needs a span end > start`);
                    return;
                  }
                  void camOps(r.ops);
                }}
                title={motionRecipe(id, compW, compH, 0, 1)?.note ?? id}
                className="rounded border border-line px-1.5 py-0.5
                  text-muted hover:text-teal disabled:opacity-40">
                {motionRecipe(id, compW, compH, 0, 1)?.label ?? id}
              </button>
            ))}
          </div>

          {/* ── embedded path binding ── */}
          <div className="mt-2 flex flex-wrap items-end gap-2 text-[11px]"
            data-testid="camera-path-controls">
            <span className="w-full text-faint">
              Motion path — the camera's authored trajectory
              (spatialpath/v1 reuse; dx/dy fold into cx/cy, tangent
              into rotation)
            </span>
            {!spec.path ? (
              <>
                <label className="text-muted">Path
                  <select value={pathSel}
                    onChange={(e) => setPathSel(e.target.value)}
                    aria-label="Camera motion path"
                    className="mt-0.5 block w-44 rounded border
                      border-line bg-panel px-1 py-0.5">
                    <option value="">— choose a path —</option>
                    {(paths ?? []).map((p) => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                </label>
                <button disabled={dis || !pathSel}
                  onClick={() => void camOps([
                    { op: "path.bind", path_id: pathSel }])}
                  title="Embed a disabled path binding in this camera's spec"
                  className="rounded border border-line px-2 py-0.5
                    text-muted hover:text-fg disabled:opacity-40">
                  Bind path (disabled)
                </button>
              </>
            ) : (
              <>
                <span className="text-muted"
                  data-testid="camera-path-state">
                  Bound to <span className="text-teal">
                    {paths?.find((p) => p.id === spec.path!.path_id)
                      ?.name ?? spec.path!.path_id}</span>
                  {" · "}{spec.path.enabled ? "enabled" : "disabled"}
                  {" · "}{spec.path.mode}
                  {" · "}{spec.path.direction}
                  {spec.path.orientation !== "none" &&
                    ` · ${spec.path.orientation}`}
                  {spec.path.keys.length > 0 &&
                    ` · ${spec.path.keys.length} progress key(s)`}
                </span>
                <button disabled={dis}
                  onClick={() => void camOps([
                    { op: "path.enable",
                      enabled: !spec.path!.enabled }])}
                  className="rounded border border-line px-2 py-0.5
                    text-muted hover:text-fg disabled:opacity-40">
                  {spec.path.enabled ? "Disable path" : "Enable path"}
                </button>
                <label className="text-muted">Mode
                  <select value={spec.path.mode} disabled={dis}
                    onChange={(e) => void camOps([
                      { op: "path.mode",
                        mode: e.target.value as
                          "parametric" | "distance" }])}
                    aria-label="Path progress mode"
                    className="mt-0.5 block w-28 rounded border
                      border-line bg-panel px-1 py-0.5">
                    <option value="parametric">parametric</option>
                    <option value="distance">distance</option>
                  </select>
                </label>
                <label className="text-muted">Direction
                  <select value={spec.path.direction} disabled={dis}
                    onChange={(e) => void camOps([
                      { op: "path.direction",
                        direction: e.target.value as
                          "forward" | "reverse" }])}
                    aria-label="Path direction"
                    className="mt-0.5 block w-24 rounded border
                      border-line bg-panel px-1 py-0.5">
                    <option value="forward">forward</option>
                    <option value="reverse">reverse</option>
                  </select>
                </label>
                <label className="text-muted">Orientation
                  <select value={spec.path.orientation} disabled={dis}
                    onChange={(e) => void camOps([
                      { op: "path.orientation",
                        orientation: e.target.value as
                          "none" | "tangent" }])}
                    aria-label="Path orientation"
                    className="mt-0.5 block w-24 rounded border
                      border-line bg-panel px-1 py-0.5">
                    <option value="none">none</option>
                    <option value="tangent">tangent</option>
                  </select>
                </label>
                <button disabled={dis}
                  onClick={() => void camOps([
                    { op: "progress.set",
                      frame: Math.max(0, Math.round(clipLocal)),
                      value: 0 }])}
                  title="Add a u=0 progress key at the playhead"
                  className="rounded border border-line px-2 py-0.5
                    text-muted hover:text-fg disabled:opacity-40">
                  Key u at playhead
                </button>
                <button disabled={dis}
                  onClick={() => void camOps([{ op: "path.unbind" }])}
                  title="Remove the embedded binding — the path stays in the library"
                  className="rounded border border-line px-2 py-0.5
                    text-muted hover:text-red-300 disabled:opacity-40">
                  Unbind
                </button>
              </>
            )}
          </div>

          {/* ── shot / timeline assignment ── */}
          <div className="mt-2 flex flex-wrap items-center gap-2
            text-[11px]" data-testid="camera-assign-controls">
            <span className="text-faint">Assignment</span>
            {clip.shot_id ? (
              shotAssignment?.camera_id === cam.id ? (
                <button disabled={dis}
                  onClick={() => void run(() => commitCamera(projectId,
                    "timeline.camera.unassign",
                    unassignCameraPayload({
                      detail, shotId: clip.shot_id })))}
                  title="Remove this shot's camera assignment"
                  className="rounded border border-line px-2 py-0.5
                    text-muted hover:text-red-300 disabled:opacity-40">
                  Unassign from shot {clip.shot_id.slice(-6)}
                </button>
              ) : (
                <button disabled={dis}
                  onClick={() => void run(() => commitCamera(projectId,
                    "timeline.camera.assign",
                    assignCameraPayload({
                      detail, shotId: clip.shot_id,
                      cameraId: cam.id })))}
                  title={shotAssignment
                    ? `Replace '${camName(shotAssignment.camera_id)}' ` +
                      "for this shot — a deterministic camera cut"
                    : "Assign to this clip's shot"}
                  className="rounded bg-action px-2 py-0.5 text-ink
                    disabled:opacity-40">
                  {shotAssignment ? "Replace shot camera" : "Assign to shot"}
                </button>
              )
            ) : (
              <span className="text-faint">
                clip has no shot — only the timeline fallback applies
              </span>
            )}
            {fallback?.camera_id === cam.id ? (
              <button disabled={dis}
                onClick={() => void run(() => commitCamera(projectId,
                  "timeline.camera.unassign",
                  unassignCameraPayload({ detail, shotId: null })))}
                title="Remove the timeline fallback camera"
                className="rounded border border-line px-2 py-0.5
                  text-muted hover:text-red-300 disabled:opacity-40">
                Clear fallback
              </button>
            ) : (
              <button disabled={dis}
                onClick={() => void run(() => commitCamera(projectId,
                  "timeline.camera.assign",
                  assignCameraPayload({
                    detail, shotId: null, cameraId: cam.id })))}
                title={fallback
                  ? `Replace fallback '${camName(fallback.camera_id)}'`
                  : "Set as the timeline fallback camera"}
                className="rounded border border-line px-2 py-0.5
                  text-muted hover:text-teal disabled:opacity-40">
                {fallback ? "Replace fallback" : "Set fallback"}
              </button>
            )}
            <span className="text-faint" data-testid="camera-assign-state">
              shot: {shotAssignment
                ? camName(shotAssignment.camera_id) : "—"}
              {" · fallback: "}
              {fallback ? camName(fallback.camera_id) : "—"}
            </span>
          </div>

          {/* ── AVEP-3-I4 camera follow (1:1 with this camera) ── */}
          <FollowPanel cam={cam} detail={detail}
            tlFrame={clip.start_frames
              + Math.max(0, Math.round(clipLocal))}
            busy={dis} onChanged={onChanged} />

          {/* ── AVEP-4-I3 tracking camera (1:1 with this camera —
               * mutually exclusive with an enabled follow) ── */}
          <TrackCameraPanel cam={cam} detail={detail}
            tlFrame={clip.start_frames
              + Math.max(0, Math.round(clipLocal))}
            busy={dis} onChanged={onChanged} />
        </>
      )}

      {cameras != null && cameras.length === 0 && (
        <p className="mt-2 text-[10px] text-faint">
          No cameras yet — create one, then assign it to a shot or the
          timeline fallback.
        </p>
      )}
      {issue && (
        <p className="mt-2 text-[11px] text-amber-200"
          data-testid="camera-issue">{issue}</p>
      )}
      {error && (
        <p className="mt-2 text-[11px] text-red-300" role="alert">{error}</p>
      )}
    </section>
  );
}
