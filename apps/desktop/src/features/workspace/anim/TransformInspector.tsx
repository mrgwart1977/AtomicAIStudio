import { useEffect, useMemo, useState } from "react";
import clsx from "clsx";
import type {
  AnimChannelRow, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { INTERP_MODES, PARAMS, SCALE_LINKED_DEFAULT } from "./animEval";
import type { AnimOp } from "./animBridge";
import {
  channelEvalFrame, EDITABLE_DOMAINS, opAnimInterp, opAnimSet,
  opTransformReset, opTransformSet,
} from "./animBridge";

/** AVEP-1-I5 — intuitive transform inspector.
 *
 * One row per canonical parameter with an understandable unit, a
 * precise numeric entry (draft → commit), per-parameter reset,
 * keyframe insertion at the playhead and interpolation selection.
 * Static / animated / disabled / evaluated / proposed states are
 * distinguished by text labels, not color alone. Linked scaling uses
 * ONE transform.set carrying both axes — atomic by construction.
 * A scale of exactly 0 is rejected at entry (it collapses the fitted
 * rect); negative scales remain valid reflection. */

export interface ParamRow {
  label: string;
  unit: string;
  /** display multiplier — opacity shows % (value·100). */
  toDisplay: (v: number) => number;
  fromDisplay: (v: number) => number;
  hint: string;
}

const ROWS: Record<string, ParamRow> = {
  pos_x: { label: "Position X", unit: "px", toDisplay: (v) => v,
    fromDisplay: (v) => v,
    hint: "horizontal offset in fitted pixels" },
  pos_y: { label: "Position Y", unit: "px", toDisplay: (v) => v,
    fromDisplay: (v) => v,
    hint: "vertical offset in fitted pixels" },
  scale_x: { label: "Scale X", unit: "×", toDisplay: (v) => v,
    fromDisplay: (v) => v,
    hint: "horizontal scale factor — negative mirrors, never 0" },
  scale_y: { label: "Scale Y", unit: "×", toDisplay: (v) => v,
    fromDisplay: (v) => v,
    hint: "vertical scale factor — negative mirrors, never 0" },
  rotation_deg: { label: "Rotation", unit: "°", toDisplay: (v) => v,
    fromDisplay: (v) => v, hint: "degrees clockwise" },
  anchor_x: { label: "Anchor X", unit: "0–1", toDisplay: (v) => v,
    fromDisplay: (v) => v,
    hint: "rotation/scale pivot, 0 = left edge, 1 = right" },
  anchor_y: { label: "Anchor Y", unit: "0–1", toDisplay: (v) => v,
    fromDisplay: (v) => v,
    hint: "rotation/scale pivot, 0 = top edge, 1 = bottom" },
  opacity: { label: "Opacity", unit: "%", toDisplay: (v) => v * 100,
    fromDisplay: (v) => v / 100,
    hint: "0% transparent → 100% opaque" },
};

/** validate one entered value for a param — returns the error string
 * or null. Mirrors canonical bounds; adds the authoring-side
 * zero-scale rejection (the evaluator accepts 0 as a keyframe value,
 * but as a static entry it collapses the rect invisibly). */
export function validateEntry(param: string, v: number): string | null {
  if (!Number.isFinite(v)) return `${param}: enter a finite number`;
  const spec = PARAMS[param];
  if (spec.minimum !== null && v < spec.minimum) {
    return `${param}: ${v} is below the minimum ${spec.minimum}`;
  }
  if (spec.maximum !== null && v > spec.maximum) {
    return `${param}: ${v} is above the maximum ${spec.maximum}`;
  }
  if ((param === "scale_x" || param === "scale_y") && v === 0) {
    return `${param}: a scale of 0 collapses the clip — use a small ` +
      "non-zero value (negative mirrors)";
  }
  return null;
}

/** Which params a proposal touches — used for the "proposed" chip.
 * Works off the pinned ops (param field or channel → param). */
export function proposedParams(
  ops: Array<Record<string, unknown>>,
  channels: AnimChannelRow[],
): Set<string> {
  const out = new Set<string>();
  const byId = new Map(channels.map((c) => [c.id, c]));
  for (const o of ops) {
    if (typeof o.param === "string") out.add(o.param);
    else if (typeof o.channel_id === "string") {
      const ch = byId.get(o.channel_id);
      if (ch) out.add(ch.param);
    }
    if (o.op === "transform.set" && o.values &&
        typeof o.values === "object") {
      for (const k of Object.keys(o.values as object)) out.add(k);
    }
    if (o.op === "transform.reset" && Array.isArray(o.params)) {
      for (const p of o.params as string[]) out.add(p);
    }
  }
  return out;
}

export function TransformInspector({
  clip, detail, clipLocal, extent, evaluated, proposedOps, busy, edit,
}: {
  clip: TimelineClip;
  detail: TimelineDetail;
  clipLocal: number;
  extent: number;
  evaluated: { values: Record<string, number>; unresolved: string[] };
  proposedOps: Array<Record<string, unknown>>;
  busy: boolean;
  edit: (op: AnimOp, opts?: { stage?: boolean }) => Promise<void>;
}) {
  const channels = clip.animation?.channels ?? [];
  const byParam = useMemo(
    () => new Map(channels.map((c) => [c.param, c])), [channels]);
  const proposed = useMemo(
    () => proposedParams(proposedOps, channels), [proposedOps, channels]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string | null>>({});
  const [linked, setLinked] = useState(SCALE_LINKED_DEFAULT);

  // Drop drafts/errors for params that no longer exist (refresh).
  useEffect(() => {
    setErrors((e) => Object.fromEntries(
      Object.entries(e).filter(([p]) => p in PARAMS)));
  }, [clip]);

  const inClip = clipLocal >= 0 && clipLocal < extent;

  const staticOf = (p: string) =>
    byParam.get(p)?.static_value ?? PARAMS[p].default;

  const commitEntry = (p: string) => {
    const row = ROWS[p];
    const raw = drafts[p];
    if (raw === undefined) return;
    const v = row.fromDisplay(Number(raw));
    const err = validateEntry(p, v);
    setErrors((e) => ({ ...e, [p]: err }));
    if (err) return;
    setDrafts((d) => { const n = { ...d }; delete n[p]; return n; });
    if (linked && (p === "scale_x" || p === "scale_y")) {
      void edit(opTransformSet(clip.id, { scale_x: v, scale_y: v }));
      return;
    }
    void edit(opTransformSet(clip.id, { [p]: v }));
  };

  const insertKey = (p: string) => {
    const ch = byParam.get(p) ?? null;
    // For an existing source_content channel the playhead must map
    // integrally — checked here so the preview isn't asked to refuse.
    if (ch && ch.time_domain === "source_content") {
      if (channelEvalFrame(ch, clipLocal, clip, detail) === null) {
        setErrors((e) => ({ ...e, [p]:
          "the playhead maps to a fractional source frame — move it " +
          "to a render boundary to key this channel" }));
        return;
      }
    }
    void edit(opAnimSet(clip.id, {
      param: p, frame: clipLocal, frameDomain: "clip_local",
      value: evaluated.values[p] ?? PARAMS[p].default,
      interp: "linear" }), { stage: true });
  };

  return (
    <div className="mt-3 rounded border border-line bg-card p-3"
      data-testid="transform-inspector">
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="text-[11px] font-semibold uppercase tracking-wide text-faint">
          Transform inspector
        </h4>
        <label className="ml-auto flex items-center gap-1 text-[10px] text-muted"
          title="one atomic transform.set changes both axes together">
          <input type="checkbox" checked={linked}
            onChange={(e) => setLinked(e.target.checked)}
            data-testid="scale-link" />
          link scale X/Y
        </label>
      </div>
      <p className="mt-0.5 text-[10px] text-faint">
        Static values commit directly; keyframe insertions always show a
        preview first. Evaluated = the value at the playhead.
      </p>

      <div className="mt-2 space-y-1">
        {Object.keys(PARAMS).map((p) => {
          const ch = byParam.get(p) ?? null;
          const row = ROWS[p];
          const spec = PARAMS[p];
          const editable = !ch || EDITABLE_DOMAINS.has(ch.time_domain);
          const animated = !!ch && ch.enabled && ch.keys.length > 0;
          const staticV = staticOf(p);
          const evalV = evaluated.values[p];
          const draft = drafts[p];
          const err = errors[p] ?? null;
          const state = proposed.has(p) ? "proposed"
            : !ch ? "static"
            : !ch.enabled ? "disabled"
            : animated ? "animated" : "static";
          return (
            <div key={p}
              className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded border border-line/60 bg-panel/50 px-2 py-1"
              data-testid={`tinsp-${p}`}>
              <span className="w-28 text-[11px] text-fg">
                {row.label}
                <span className="ml-1 font-mono text-[9px] text-faint">{p}</span>
              </span>
              <input type="number" step="any"
                value={draft ?? String(row.toDisplay(staticV))}
                disabled={busy || !editable}
                onChange={(e) => {
                  setDrafts((d) => ({ ...d, [p]: e.target.value }));
                  if (errors[p]) setErrors((er) => ({ ...er, [p]: null }));
                }}
                onBlur={() => { if (draft !== undefined) commitEntry(p); }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") commitEntry(p);
                  if (e.key === "Escape") {
                    setDrafts((d) => { const n = { ...d }; delete n[p];
                      return n; });
                    setErrors((er) => ({ ...er, [p]: null }));
                  }
                }}
                aria-label={`${row.label} value in ${row.unit}`}
                title={row.hint}
                className="w-24 rounded border border-line bg-card px-1.5 py-0.5 text-[11px]" />
              <span className="w-8 text-[10px] text-faint">{row.unit}</span>
              <span className={clsx(
                "rounded border px-1 text-[9px]",
                state === "proposed" ? "border-amber/50 text-amber-300"
                : state === "animated" ? "border-teal/40 text-teal"
                : state === "disabled" ? "border-line text-faint"
                : "border-line/60 text-muted")}
                data-testid={`tinsp-state-${p}`}>
                {state}
              </span>
              <span className="font-mono text-[10px] text-muted"
                title={evaluated.unresolved.includes(p)
                  ? "playhead maps to a non-integral source frame — " +
                    "the evaluated value is not defined here (static shown)"
                  : `evaluated ${p} at clip-local ${clipLocal}`}>
                = {evalV !== undefined
                  ? `${Math.round(row.toDisplay(evalV) * 1000) / 1000}${row.unit}`
                  : "—"}
              </span>
              <span className="ml-auto flex items-center gap-1">
                <button disabled={busy || !editable || !inClip}
                  onClick={() => insertKey(p)}
                  title={inClip
                    ? `insert a ${p} keyframe at clip-local ${clipLocal} (previewed first)`
                    : "move the playhead inside the clip to add a keyframe"}
                  className="rounded border border-line px-1.5 py-0.5 text-[10px] text-muted hover:text-teal disabled:opacity-40">
                  ＋key
                </button>
                {ch && ch.keys.length > 0 && (
                  <select aria-label={`${row.label} interpolation`}
                    defaultValue=""
                    disabled={busy || !editable}
                    onChange={(e) => {
                      if (e.target.value) {
                        void edit(opAnimInterp(clip.id, {
                          channelId: ch.id, interp: e.target.value }));
                        e.target.value = "";
                      }
                    }}
                    className="rounded border border-line bg-card px-1 py-0.5 text-[10px] text-muted">
                    <option value="" disabled>interp…</option>
                    {INTERP_MODES.map((m) =>
                      <option key={m} value={m}>{m} all keys</option>)}
                  </select>
                )}
                <button disabled={busy || !editable ||
                    (ch?.static_value === null || ch?.static_value === undefined)}
                  onClick={() => void edit(opTransformReset(clip.id, [p]))}
                  title={`restore ${p} to the neutral ${row.toDisplay(spec.default)}${row.unit}`}
                  className="rounded border border-line px-1.5 py-0.5 text-[10px] text-muted hover:text-amber-300 disabled:opacity-40">
                  reset
                </button>
              </span>
              {err && (
                <p role="alert"
                  className="w-full text-[10px] text-red-300">{err}</p>
              )}
            </div>
          );
        })}
      </div>

      {/* geometric schematic — clearly labeled, never a rendered frame */}
      <div className="mt-2 flex items-center gap-3 rounded border border-line/50 bg-panel/40 px-2 py-1.5"
        data-testid="transform-schematic">
        <svg width="96" height="54" viewBox="0 0 96 54"
          aria-hidden className="shrink-0 text-faint">
          <rect x="8" y="6" width="80" height="42" fill="none"
            stroke="currentColor" strokeWidth="1" rx="2" />
          <circle
            cx={8 + 80 * (evaluated.values.anchor_x ?? 0.5)}
            cy={6 + 42 * (evaluated.values.anchor_y ?? 0.5)}
            r="3" fill="none" stroke="currentColor" strokeWidth="1.2" />
          <line x1="8" y1="27" x2={8 + (evaluated.values.pos_x ?? 0) * 0.3 + 40}
            y2={27 - (evaluated.values.pos_y ?? 0) * 0.3}
            stroke="currentColor" strokeWidth="1" strokeDasharray="2 2" />
        </svg>
        <p className="text-[9px] leading-snug text-faint">
          Schematic of anchor (○), position offset (⇢) and fitted rect —
          orientation aid only, <strong>not rendered video</strong>.
          Rotation {Math.round((evaluated.values.rotation_deg ?? 0) * 10) / 10}°
          · scale {Math.round((evaluated.values.scale_x ?? 1) * 100) / 100}×/
          {Math.round((evaluated.values.scale_y ?? 1) * 100) / 100}×
          · opacity {Math.round((evaluated.values.opacity ?? 1) * 100)}%.
        </p>
      </div>
    </div>
  );
}
