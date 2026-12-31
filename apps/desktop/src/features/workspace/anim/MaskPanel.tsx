/** AVEP-4-I2 — masking inspector.
 *
 * The governed masking surface bound to the selected clip inside the
 * Professional workspace. A mask is a clip-scoped maskshape/v1 row in
 * the clip's ordered maskstack/v1 (≤64 members); every mutation rides
 * the governed mask.* commands (UCC preview → approval → commit)
 * pinned by expected_mask_revision. Simple ops commit on a single
 * explicit action; create/delete preview first so the planner's own
 * effects card carries the approval. Evaluations shown here are
 * deterministic authoring evaluations at the playhead's source frame
 * — never rendered output. The geometry canvas edits source-space
 * coordinates honestly; it draws no source imagery.
 */

import { useEffect, useState } from "react";
import {
  listAssetVersions, listClipMasks, listProjectCommands,
  listTracks, maskEvalAt, redoCommand, undoCommand,
} from "../../../api/client";
import type {
  CommandJournalEntry, CommandProposal, MaskEvalOut, MaskRow,
  TimelineClip, TimelineDetail, TrackingTrackRow,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";
import {
  commitMask, createMaskPayload, deleteMaskPayload,
  duplicateMaskPayload, maskOpsPayload, maskReorderPayload,
  opBind, opCorrect, opEnable, opGeometrySet, opKeyAdd, opKeyDelete,
  opKeyMove, opKeyUpdate, opPropsSet, opUnbind, opBindingUpdate,
  previewMask,
  type MaskOp, type MaskShape,
} from "./maskBridge";
import { MaskCanvas } from "./MaskCanvas";

const KINDS = ["rect", "ellipse", "polygon", "bezier"] as const;
const COMBINES = ["add", "subtract", "intersect"] as const;
const KEY_CHANNELS = ["geometry", "opacity", "feather",
                      "expansion"] as const;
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

/** Default create geometry in source space — centered quarter-frame
 * shape, deterministic so the same source always seeds identically. */
function defaultShape(kind: string, w: number, h: number): MaskShape {
  const cx = Math.round(w / 2), cy = Math.round(h / 2);
  if (kind === "ellipse") {
    return { kind: "ellipse",
      ellipse: { cx, cy, rx: Math.round(w / 8),
                 ry: Math.round(h / 8), rotation_deg: 0 } };
  }
  if (kind === "polygon") {
    const qw = Math.round(w / 8), qh = Math.round(h / 8);
    return { kind: "polygon", polygon: {
      fill_rule: "nonzero",
      vertices: [
        { id: "v0", x: cx - qw, y: cy - qh },
        { id: "v1", x: cx + qw, y: cy - qh },
        { id: "v2", x: cx, y: cy + qh }] } };
  }
  if (kind === "bezier") {
    const rx = Math.round(w / 8), ry = Math.round(h / 8);
    return { kind: "bezier", bezier: { anchors: [
      { id: "a", x: cx + rx, y: cy,
        in: [cx + rx, cy - ry / 2], out: [cx + rx, cy + ry / 2],
        mode: "corner" },
      { id: "b", x: cx - rx, y: cy,
        in: [cx - rx, cy + ry / 2], out: [cx - rx, cy - ry / 2],
        mode: "corner" }] } };
  }
  return { kind: "rect",
    rect: { cx, cy, w: Math.round(w / 4), h: Math.round(h / 4),
            rotation_deg: 0 } };
}

export function MaskPanel({ clip, clipLocal,
                            busy, onChanged }: {
  clip: TimelineClip;
  detail: TimelineDetail;
  /** Clip-local frame at the playhead — mask frames are SOURCE
   * frames (clip.in_frame + clipLocal). */
  clipLocal: number;
  busy: boolean;
  onChanged: () => Promise<unknown> | void;
}) {
  const projectId = useApp((s) => s.currentProjectId) ?? "";
  const editMaskId = useApp((s) => s.editMaskId);
  const selectEditMask = useApp((s) => s.selectEditMask);
  const [stack, setStack] = useState<MaskRow[] | null>(null);
  const [srcDims, setSrcDims] = useState<
    { w: number; h: number; frames: number } | null>(null);
  const [trackLib, setTrackLib] = useState<TrackingTrackRow[]>([]);
  const [journal, setJournal] =
    useState<CommandJournalEntry[] | null>(null);
  const [live, setLive] = useState<MaskEvalOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [issue, setIssue] = useState<string | null>(null);
  const [localBusy, setLocalBusy] = useState(false);
  const [createKind, setCreateKind] =
    useState<(typeof KINDS)[number]>("rect");
  const [createName, setCreateName] = useState("");
  const [confirmDel, setConfirmDel] = useState<
    { proposal: CommandProposal; maskId: string;
      revision: number } | null>(null);
  const [confirmCreate, setConfirmCreate] =
    useState<CommandProposal | null>(null);
  const [createPayload, setCreatePayload] =
    useState<Record<string, unknown> | null>(null);
  const [keyChannel, setKeyChannel] =
    useState<(typeof KEY_CHANNELS)[number]>("geometry");
  const [bindTrackId, setBindTrackId] = useState<string>("");

  const srcLocal = Math.max(0, clip.in_frame + clipLocal);

  async function refresh() {
    if (!projectId) return;
    try {
      const out = await listClipMasks(projectId, clip.id);
      setStack(out.masks);
    } catch { setStack([]); }
    listProjectCommands(projectId)
      .then(setJournal)
      .catch(() => setJournal(null));
  }
  useEffect(() => { void refresh(); }, [projectId, clip.id]);

  /* bindable tracks — same-source targets only (a binding resolves
   * in the mask's source space; the store refuses cross-source).
   * Re-fetched on picker focus — tracks created while this panel is
   * open must appear without a remount. */
  async function loadTracks() {
    if (!projectId) { setTrackLib([]); return; }
    try {
      const rows = await listTracks(projectId);
      setTrackLib(rows.filter(
        (t) => t.source_asset_id === clip.source_asset_id));
    } catch { setTrackLib([]); }
  }
  useEffect(() => { void loadTracks(); },
    [projectId, clip.source_asset_id]);

  /* source dims for the canvas + create defaults — the pinned
   * version's probe (the same geometry the backend binds). */
  useEffect(() => {
    if (!projectId) return;
    let stale = false;
    listAssetVersions(projectId, clip.source_asset_id)
      .then((vs) => {
        if (stale) return;
        const v = vs.find((x) => x.id === clip.source_version_id)
          ?? vs[vs.length - 1];
        const p = v?.media_json?.probe;
        if (p?.width && p?.height) {
          setSrcDims({ w: Number(p.width), h: Number(p.height),
                       frames: Number(p.frames ?? 0) });
        }
      })
      .catch(() => { if (!stale) setSrcDims(null); });
    return () => { stale = true; };
  }, [projectId, clip.source_asset_id, clip.source_version_id]);

  const masks = stack ?? [];
  const mask = masks.find((m) => m.id === editMaskId)
    ?? masks[0] ?? null;
  const doc = mask?.doc ?? null;
  const anim = (doc?.animation ?? {}) as Record<string,
    { id: string; frame: number; interp?: string;
      origin?: string }[]>;
  const keys = (anim[keyChannel] ?? [])
    .slice().sort((a, b) => a.frame - b.frame);
  const curKeyIdx = keys.findIndex((k) => k.frame === srcLocal);
  const nextKey = keys.find((k) => k.frame > srcLocal) ?? null;
  const prevKey = [...keys].reverse().find(
    (k) => k.frame < srcLocal) ?? null;
  const dis = busy || localBusy;

  /* Live deterministic evaluation at the playhead — the backend is
   * authoritative; this is authoring evaluation only. */
  useEffect(() => {
    if (!projectId || !mask) { setLive(null); return; }
    let stale = false;
    const t = setTimeout(() => {
      maskEvalAt(projectId, mask.id, srcLocal)
        .then((r) => { if (!stale) setLive(r); })
        .catch(() => { if (!stale) setLive(null); });
    }, 120);
    return () => { stale = true; clearTimeout(t); };
  }, [projectId, mask?.id, mask?.revision, srcLocal]);

  async function run(commit: () => Promise<unknown>): Promise<void> {
    setError(null); setIssue(null); setLocalBusy(true);
    try {
      await commit();
      await Promise.all([refresh(), onChanged()]);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      void refresh();
    } finally { setLocalBusy(false); }
  }

  function ops(ops: MaskOp[], mid?: string) {
    const m = mid ? masks.find((x) => x.id === mid) : mask;
    if (!m) return;
    return run(() => commitMask(projectId, "mask.ops",
      maskOpsPayload({ maskId: m.id, ops,
        expectedMaskRevision: m.revision })));
  }

  /* Governed mask undo/redo — the entity-command journal path
   * (POST /commands/{id}/undo|redo), NOT the timeline undo stack:
   * timeline.undo walks the timeline doc journal (clip.insert etc.)
   * and cannot reverse mask ops. Journal is newest-first; only the
   * mask commands scoped to this clip's stack apply. */
  const clipMaskIds = new Set(masks.map((m) => m.id));
  const clipMaskCmds = (journal ?? []).filter(
    (c) => c.command_type.startsWith("mask.") &&
      (c.payload_json?.clip_id === clip.id ||
        clipMaskIds.has(String(c.payload_json?.mask_id ?? ""))));
  const UNDOABLE_TYPES = ["mask.update", "mask.ops", "mask.reorder"];
  const lastUndo = clipMaskCmds.find(
    (c) => c.status === "committed" &&
      UNDOABLE_TYPES.includes(c.command_type)) ?? null;
  const lastRedo = clipMaskCmds.find(
    (c) => c.status === "undone" &&
      UNDOABLE_TYPES.includes(c.command_type)) ?? null;

  /** Geometry edit delivered by the canvas — a staged governed
   * keyframe when the playhead sits on a geometry key, else a plain
   * geometry.set on the base shape. */
  function onCanvasChange(shape: MaskShape) {
    if (!mask || !doc) return;
    const gk = (anim.geometry ?? []).find(
      (k) => k.frame === srcLocal);
    if (gk) {
      void ops([opKeyUpdate({ channel: "geometry", keyId: gk.id,
        shape })]);
    } else {
      void ops([opGeometrySet(shape)]);
    }
  }

  function move(mid: string, dir: -1 | 1) {
    const ids = masks.map((m) => m.id);
    const i = ids.indexOf(mid);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    void run(() => commitMask(projectId, "mask.reorder",
      maskReorderPayload({ clipId: clip.id, maskIds: ids })));
  }

  const bind = (doc?.binding ?? null) as {
    enabled?: boolean; track_id?: string | null; ref_frame?: number;
    mode?: string; confidence_min?: number;
    lost_policy?: string } | null;
  const boundTrack = bind?.track_id
    ? trackLib.find((t) => t.id === bind.track_id) ?? null
    : null;

  return (
    <div className="mt-3 rounded border border-line/60 bg-panel/40 p-2"
      data-testid="mask-panel">
      <div className="flex items-center gap-2">
        <h4 className="text-[11px] font-semibold text-teal">
          Masking — maskstack/v1
        </h4>
        <span className="text-faint" data-testid="mask-count">
          {masks.length}/64 on this clip
        </span>
        {mask && (
          <span className="text-faint" data-testid="mask-revision">
            rev {mask.revision}
          </span>
        )}
        <span className="ml-auto flex gap-1">
          <button disabled={dis || !lastUndo}
            onClick={() => lastUndo && void run(
              () => undoCommand(projectId, lastUndo.id))}
            title={lastUndo
              ? `Undo ${lastUndo.command_type}`
              : "No committed mask edit to undo"}
            className="rounded border border-line px-1.5 py-0.5
              text-faint disabled:opacity-40"
            data-testid="mask-undo">
            undo
          </button>
          <button disabled={dis || !lastRedo}
            onClick={() => lastRedo && void run(
              () => redoCommand(projectId, lastRedo.id))}
            title={lastRedo
              ? `Redo ${lastRedo.command_type}`
              : "No undone mask edit to redo"}
            className="rounded border border-line px-1.5 py-0.5
              text-faint disabled:opacity-40"
            data-testid="mask-redo">
            redo
          </button>
        </span>
      </div>
      <p className="mt-0.5 text-faint">
        Source-space alpha masks — enabled members render in export;
        a disabled member is committed but inert. Every change is a
        governed mask.* command — undo/redo reverse the last applied
        mask edit on this clip via the command journal.
      </p>
      {error && (
        <p className="mt-1 text-red-300" data-testid="mask-error">
          {error}
        </p>)}
      {issue && (
        <p className="mt-1 text-amber-300" data-testid="mask-issue">
          {issue}
        </p>)}

      {/* ── stack list + ordering ─────────────────────────────── */}
      <div className="mt-2 space-y-0.5" data-testid="mask-stack">
        {masks.map((m, i) => (
          <div key={m.id}
            className={`flex items-center gap-1.5 rounded border px-1.5
              py-1 ${m.id === mask?.id
                ? "border-teal/60 bg-teal/5" : "border-line/50"}`}>
            <button disabled={dis}
              onClick={() => selectEditMask(m.id)}
              className="min-w-0 flex-1 truncate text-left"
              data-testid={`mask-row-${i}`}>
              <span className={m.enabled ? "text-fg" : "text-faint"}>
                {m.name || m.id}
              </span>
              <span className="ml-1 text-faint">
                {(m.doc?.shape?.kind ?? "?")}{!m.enabled
                  ? " · disabled" : ""}
                {(m.doc?.op ?? "add") !== "add"
                  ? ` · ${m.doc?.op}` : ""}
                {m.doc?.inverted ? " · inverted" : ""}
              </span>
            </button>
            <button disabled={dis || i === 0} title="Move up the stack"
              onClick={() => move(m.id, -1)}
              className="px-1 text-faint hover:text-fg
                disabled:opacity-30"
              data-testid={`mask-up-${i}`}>↑</button>
            <button disabled={dis || i === masks.length - 1}
              title="Move down the stack"
              onClick={() => move(m.id, 1)}
              className="px-1 text-faint hover:text-fg
                disabled:opacity-30"
              data-testid={`mask-down-${i}`}>↓</button>
            <button disabled={dis} title="Duplicate this mask"
              onClick={() => void run(() => commitMask(projectId,
                "mask.duplicate", duplicateMaskPayload(m.id)))}
              className="px-1 text-faint hover:text-fg
                disabled:opacity-30"
              data-testid={`mask-dup-${i}`}>⧉</button>
            <button disabled={dis} title="Delete this mask"
              onClick={() => void previewMask(projectId, "mask.delete",
                deleteMaskPayload(m.id, m.revision))
                  .then((p) => setConfirmDel({
                    proposal: p, maskId: m.id,
                    revision: m.revision }))
                  .catch((e) => setError(
                    e instanceof Error ? e.message : String(e)))}
              className="px-1 text-faint hover:text-red-300
                disabled:opacity-30"
              data-testid={`mask-del-${i}`}>✕</button>
          </div>
        ))}
        {masks.length === 0 && (
          <p className="text-faint" data-testid="mask-empty">
            No masks on this clip yet — create one below or ask the
            assistant ("create a rectangle mask").
          </p>)}
      </div>

      {confirmDel && (
        <div className="mt-1.5 rounded border border-red-400/50
          bg-red-500/5 p-1.5" data-testid="mask-delete-proposal">
          <p className="text-red-200">{confirmDel.proposal.summary}</p>
          <div className="mt-1 flex gap-1">
            <button disabled={dis}
              onClick={() => void run(async () => {
                await commitMask(projectId, "mask.delete",
                  deleteMaskPayload(confirmDel.maskId,
                    confirmDel.revision));
                setConfirmDel(null);
              })}
              className="rounded bg-red-500/80 px-2 py-0.5 text-ink
                disabled:opacity-40"
              data-testid="mask-delete-apply">
              Delete</button>
            <button disabled={dis}
              onClick={() => setConfirmDel(null)}
              className="rounded border border-line px-2 py-0.5
                text-muted">
              Cancel</button>
          </div>
        </div>
      )}

      {/* ── create ────────────────────────────────────────────── */}
      <div className="mt-2 flex flex-wrap items-end gap-2 rounded
        border border-line/50 p-1.5" data-testid="mask-create">
        <label className="text-muted">Shape
          <select value={createKind}
            onChange={(e) => setCreateKind(
              e.target.value as typeof createKind)}
            disabled={dis} aria-label="Mask shape kind"
            className="ml-1 rounded border border-line bg-card
              px-1 py-0.5">
            {KINDS.map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
        </label>
        <label className="text-muted">Name
          <input value={createName} disabled={dis}
            onChange={(e) => setCreateName(e.target.value)}
            aria-label="Mask name" placeholder="optional"
            className="ml-1 w-24 rounded border border-line bg-card
              px-1 py-0.5" />
        </label>
        <button disabled={dis || !srcDims}
          onClick={() => {
            if (!srcDims) return;
            const payload = createMaskPayload({
              clipId: clip.id,
              shape: defaultShape(createKind, srcDims.w, srcDims.h),
              name: createName || undefined,
              enabled: true });
            void previewMask(projectId, "mask.create", payload)
              .then((p) => { setCreatePayload(payload);
                             setConfirmCreate(p); })
              .catch((e) => setError(
                e instanceof Error ? e.message : String(e)));
          }}
          className="rounded bg-action px-2 py-0.5 text-ink
            disabled:opacity-40"
          data-testid="mask-create-btn">
          Create {createKind} mask
        </button>
        {!srcDims && (
          <span className="text-faint">resolving source dims…</span>)}
      </div>
      {confirmCreate && createPayload && (
        <div className="mt-1.5 rounded border border-amber/50
          bg-amber/5 p-1.5" data-testid="mask-create-proposal">
          <p className="text-amber-200">{confirmCreate.summary}</p>
          <div className="mt-1 flex gap-1">
            <button disabled={dis}
              onClick={() => void run(async () => {
                await commitMask(projectId, "mask.create",
                  createPayload);
                setConfirmCreate(null); setCreatePayload(null);
                setCreateName("");
              })}
              className="rounded bg-action px-2 py-0.5 text-ink
                disabled:opacity-40"
              data-testid="mask-create-apply">
              Create</button>
            <button disabled={dis}
              onClick={() => { setConfirmCreate(null);
                               setCreatePayload(null); }}
              className="rounded border border-line px-2 py-0.5
                text-muted">
              Cancel</button>
          </div>
        </div>
      )}

      {/* ── selected mask ─────────────────────────────────────── */}
      {mask && doc && (
        <div className="mt-2 space-y-2" data-testid="mask-inspector">
          <div className="flex flex-wrap items-center gap-2">
            <button disabled={dis}
              onClick={() => void ops([opEnable(!mask.enabled)])}
              className={`rounded px-2 py-0.5 text-ink
                disabled:opacity-40 ${mask.enabled
                  ? "bg-teal" : "bg-panel border border-line"}`}
              data-testid="mask-enable">
              {mask.enabled ? "Enabled" : "Disabled"}
            </button>
            <label className="text-muted">Combine
              <select value={doc.op ?? "add"} disabled={dis}
                onChange={(e) => void ops([opPropsSet({
                  combine: e.target.value as "add" | "subtract" |
                    "intersect" })])}
                aria-label="Mask combine operation"
                data-testid="mask-combine"
                className="ml-1 rounded border border-line bg-card
                  px-1 py-0.5">
                {COMBINES.map((c) =>
                  <option key={c} value={c}>{c}</option>)}
              </select>
            </label>
            <NumField label="Opacity" value={doc.opacity ?? 1}
              disabled={dis} step="0.05"
              onCommit={(v) => void ops([opPropsSet({
                opacity: Math.max(0, Math.min(1, v)) })])} />
            <NumField label="Feather" value={doc.feather ?? 0}
              disabled={dis}
              onCommit={(v) => void ops([opPropsSet({
                feather: Math.max(0, v) })])} />
            <NumField label="Expansion" value={doc.expansion ?? 0}
              disabled={dis}
              onCommit={(v) => void ops([opPropsSet({
                expansion: v })])} />
            <button disabled={dis}
              onClick={() => void ops([opPropsSet({
                inverted: !(doc.inverted ?? false) })])}
              className={`rounded px-2 py-0.5 disabled:opacity-40
                ${doc.inverted
                  ? "bg-amber/70 text-ink"
                  : "border border-line text-muted"}`}
              data-testid="mask-invert">
              {doc.inverted ? "Inverted" : "Invert"}
            </button>
          </div>

          {/* numeric geometry — the canvas handles drag editing;
              these fields carry the same governed ops */}
          <div className="flex flex-wrap items-end gap-2"
            data-testid="mask-geometry">
            {doc.shape.kind === "rect" && (() => {
              const r = doc.shape.rect as Record<string, number>;
              const set = (patch: Record<string, number>) =>
                void ops([opGeometrySet({ kind: "rect",
                  rect: { ...r, ...patch } })]);
              return (<>
                <NumField label="cx" value={r.cx} disabled={dis}
                  onCommit={(v) => set({ cx: v })} />
                <NumField label="cy" value={r.cy} disabled={dis}
                  onCommit={(v) => set({ cy: v })} />
                <NumField label="w" value={r.w} disabled={dis}
                  onCommit={(v) => set({ w: Math.max(0.5, v) })} />
                <NumField label="h" value={r.h} disabled={dis}
                  onCommit={(v) => set({ h: Math.max(0.5, v) })} />
                <NumField label="rot°" value={r.rotation_deg ?? 0}
                  disabled={dis}
                  onCommit={(v) => set({ rotation_deg: v })} />
              </>);
            })()}
            {doc.shape.kind === "ellipse" && (() => {
              const el = doc.shape.ellipse as Record<string, number>;
              const set = (patch: Record<string, number>) =>
                void ops([opGeometrySet({ kind: "ellipse",
                  ellipse: { ...el, ...patch } })]);
              return (<>
                <NumField label="cx" value={el.cx} disabled={dis}
                  onCommit={(v) => set({ cx: v })} />
                <NumField label="cy" value={el.cy} disabled={dis}
                  onCommit={(v) => set({ cy: v })} />
                <NumField label="rx" value={el.rx} disabled={dis}
                  onCommit={(v) => set({ rx: Math.max(0.5, v) })} />
                <NumField label="ry" value={el.ry} disabled={dis}
                  onCommit={(v) => set({ ry: Math.max(0.5, v) })} />
                <NumField label="rot°" value={el.rotation_deg ?? 0}
                  disabled={dis}
                  onCommit={(v) => set({ rotation_deg: v })} />
              </>);
            })()}
            {(doc.shape.kind === "polygon" ||
              doc.shape.kind === "bezier") && (
              <span className="text-faint">
                {doc.shape.kind === "polygon"
                  ? `${(doc.shape.polygon as { vertices: unknown[] })
                      .vertices.length} vertices`
                  : `${(doc.shape.bezier as { anchors: unknown[] })
                      .anchors.length} anchors`}
                {" — drag points/handles in the canvas below"}
              </span>
            )}
          </div>

          {srcDims && (
            <MaskCanvas shape={(live?.shape ?? doc.shape) as MaskShape}
              srcW={srcDims.w} srcH={srcDims.h}
              busy={dis} onChange={onCanvasChange} />)}

          {/* ── keyframes ─────────────────────────────────────── */}
          <div className="rounded border border-line/50 p-1.5"
            data-testid="mask-keys">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-muted">Keys on</span>
              <select value={keyChannel}
                onChange={(e) => setKeyChannel(
                  e.target.value as typeof keyChannel)}
                disabled={dis} aria-label="Mask key channel"
                className="rounded border border-line bg-card
                  px-1 py-0.5">
                {KEY_CHANNELS.map((c) =>
                  <option key={c} value={c}>{c}</option>)}
              </select>
              <button disabled={dis || !prevKey}
                onClick={() => setIssue(
                  "jump to the key's frame in the timeline to edit " +
                  "it — keyframe navigation follows the playhead")}
                className="rounded border border-line px-1.5 py-0.5
                  text-muted disabled:opacity-40"
                title={prevKey ? `previous key f${prevKey.frame}`
                              : "no earlier key"}
                data-testid="mask-key-prev">◀</button>
              <span className="text-faint" data-testid="mask-key-pos">
                {keys.length === 0 ? "no keys"
                  : curKeyIdx >= 0
                    ? `key ${curKeyIdx + 1}/${keys.length} ` +
                      `@f${keys[curKeyIdx].frame}`
                    : `between keys (${keys.length} on channel)`}
              </span>
              <button disabled={dis || !nextKey}
                onClick={() => setIssue(
                  "jump to the key's frame in the timeline to edit " +
                  "it — keyframe navigation follows the playhead")}
                className="rounded border border-line px-1.5 py-0.5
                  text-muted disabled:opacity-40"
                title={nextKey ? `next key f${nextKey.frame}`
                              : "no later key"}
                data-testid="mask-key-next">▶</button>
              <button disabled={dis}
                onClick={() => {
                  if (!mask) return;
                  const id = `k${srcLocal}-${Math.random()
                    .toString(36).slice(2, 8)}`;
                  const base = keyChannel === "geometry"
                    ? { shape: (live?.shape ?? doc.shape) as MaskShape }
                    : { value: Number(
                        doc[keyChannel as "opacity"] ?? 0) };
                  void ops([opKeyAdd({
                    channel: keyChannel, frame: srcLocal, id,
                    interp: "hold", origin: "manual", ...base })]);
                }}
                className="rounded border border-line px-2 py-0.5
                  text-muted disabled:opacity-40"
                data-testid="mask-key-add">
                + key at f{srcLocal}
              </button>
              {curKeyIdx >= 0 && (
                <>
                  <button disabled={dis}
                    onClick={() => void ops([opKeyMove({
                      channel: keyChannel,
                      keyId: keys[curKeyIdx].id,
                      toFrame: srcLocal + 1 })])}
                    className="rounded border border-line px-1.5
                      py-0.5 text-muted disabled:opacity-40"
                    title="nudge this key one source frame later"
                    data-testid="mask-key-nudge">
                    →f{srcLocal + 1}
                  </button>
                  <button disabled={dis}
                    onClick={() => void ops([opKeyDelete({
                      channel: keyChannel,
                      keyId: keys[curKeyIdx].id })])}
                    className="rounded border border-line px-1.5
                      py-0.5 text-red-300 disabled:opacity-40"
                    data-testid="mask-key-delete">
                    delete key
                  </button>
                </>
              )}
            </div>
            {keys.length > 0 && (
              <p className="mt-1 text-faint" data-testid="mask-key-list">
                {keys.map((k) =>
                  `f${k.frame}${k.origin ? ` (${k.origin})` : ""}`)
                  .join("  ")}
              </p>)}
          </div>

          {/* ── tracking binding ──────────────────────────────── */}
          <div className="rounded border border-line/50 p-1.5"
            data-testid="mask-binding">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-muted">Tracking link</span>
              {bind?.enabled && bind.track_id ? (
                <>
                  <span className="text-teal"
                    data-testid="mask-bind-status">
                    {boundTrack
                      ? `bound to '${boundTrack.name || boundTrack.id}'`
                      : `bound to ${bind.track_id}`}
                    {bind.mode ? ` · ${bind.mode}` : ""}
                  </span>
                  <label className="text-muted">On lost target
                    <select value={bind.lost_policy ?? "hold_last"}
                      disabled={dis}
                      onChange={(e) => void ops([opBindingUpdate({
                        lostPolicy: e.target.value as
                          "hold_last" | "use_authored" | "refuse" })])}
                      aria-label="Lost-target policy"
                      data-testid="mask-lost-policy"
                      className="ml-1 rounded border border-line bg-card
                        px-1 py-0.5">
                      <option value="hold_last">hold last</option>
                      <option value="use_authored">use authored</option>
                      <option value="refuse">refuse</option>
                    </select>
                  </label>
                  <button disabled={dis}
                    onClick={() => void ops([opUnbind()])}
                    className="rounded border border-line px-1.5
                      py-0.5 text-muted disabled:opacity-40"
                    data-testid="mask-unbind">
                    unbind
                  </button>
                </>
              ) : (
                <>
                  <select value={bindTrackId} disabled={dis}
                    onFocus={() => void loadTracks()}
                    onChange={(e) => setBindTrackId(e.target.value)}
                    aria-label="Tracking target"
                    data-testid="mask-bind-target"
                    className="rounded border border-line bg-card
                      px-1 py-0.5">
                    <option value="">
                      {trackLib.length === 0
                        ? "no same-source tracks — create one first"
                        : "choose a track…"}
                    </option>
                    {trackLib.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name || t.id} ({t.kind}{t.enabled
                          ? "" : ", disabled"})
                      </option>))}
                  </select>
                  <button disabled={dis || !bindTrackId}
                    onClick={() => void ops([opBind({
                      trackId: bindTrackId,
                      refFrame: srcLocal })])}
                    className="rounded bg-action px-2 py-0.5 text-ink
                      disabled:opacity-40"
                    data-testid="mask-bind">
                    bind at f{srcLocal}
                  </button>
                </>
              )}
            </div>
            {live?.binding && (
              <p className="mt-1 text-faint"
                data-testid="mask-bind-eval">
                {live.binding.status
                  ? `binding status: ${live.binding.status}` +
                    (live.binding.reason
                      ? ` — ${live.binding.reason}` : "")
                  : ""}
                {live.binding.transform
                  ? ` · transform d=(${fmt(live.binding.transform.dx)},` +
                    `·) scale ${fmt(live.binding.transform.sx)}×`
                  : ""}
              </p>)}
          </div>

          {/* manual correction at the playhead — user authority, an
              authored geometry keyframe pinned at this source frame */}
          {live && (
            <div className="flex flex-wrap items-center gap-2"
              data-testid="mask-correct">
              <button disabled={dis || !live.shape}
                onClick={() => void ops([opCorrect({
                  frame: srcLocal,
                  shape: live.shape as MaskShape })])}
                className="rounded border border-line px-2 py-0.5
                  text-muted disabled:opacity-40"
                title={"Pin the evaluated geometry at this frame " +
                  "as an authored correction (origin: manual)"}
                data-testid="mask-correct-btn">
                pin correction at f{srcLocal}
              </button>
              {live.coverage && (
                <span className="text-faint" data-testid="mask-coverage">
                  eval f{live.frame}: mean α{" "}
                  {fmt(live.coverage.alpha_mean)}
                </span>)}
            </div>)}
        </div>)}
    </div>
  );
}
