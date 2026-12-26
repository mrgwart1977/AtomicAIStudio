/** AVEP-2-I4 — preset library controls (packages F+G).
 *
 * A browsable/searchable library of built-in and user animation
 * presets living inside the existing animation editing workflow.
 * Guided users get recommended defaults and honest compatibility
 * labels; professional users get the full parameter surface —
 * declared params, duration/direction/intensity, placement, exclusion
 * and explicit replace. Apply STAGES an anim.preset_apply op through
 * the shared governed path (stage → preview → approval → commit);
 * library mutations (capture/rename/duplicate/favorite/delete) ride
 * the anim.preset.* commands with revision pins. The inline curve is
 * a SCHEMATIC of the template's declared keys — never rendered video. */

import { useCallback, useEffect, useRef, useState } from "react";
import clsx from "clsx";
import type {
  AnimPreset, TimelineClip,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";
import {
  fetchPresets, presetCommand, schematic, type PresetFilters,
} from "./presetBridge";
import { opPresetApply, type AnimOp } from "./animBridge";

const INPUT = "ml-1 w-20 rounded border border-line bg-card px-2 py-0.5";
const BTN = "rounded border border-line px-1.5 py-0.5 text-[10px] " +
  "text-muted hover:text-teal disabled:opacity-40";
const DLG = "mt-1.5 rounded border border-teal/40 bg-panel p-2 text-[11px]";

function Schematic({ preset, params }: {
  preset: AnimPreset; params: Record<string, number>;
}) {
  const chans = schematic(preset, params);
  return (
    <div className="mt-1 space-y-0.5" data-testid="preset-schematic"
      role="img"
      aria-label={`Schematic preview of ${preset.name} — ` +
        "declaration sketch, not rendered video"}>
      {chans.map((c) => {
        const vs = c.points.map((p) => p.v);
        const lo = Math.min(...vs), hi = Math.max(...vs);
        const span = hi - lo || 1;
        const d = c.points.map((p, i) =>
          `${i ? "L" : "M"}${(p.u * 100).toFixed(1)},` +
          `${(14 - ((p.v - lo) / span) * 12).toFixed(1)}`).join(" ");
        return (
          <div key={c.param} className="flex items-center gap-1">
            <span className="w-16 truncate font-mono text-[9px] text-faint">
              {c.param}</span>
            <svg viewBox="0 0 100 16" className="h-4 flex-1"
              preserveAspectRatio="none" aria-hidden>
              <path d={d} fill="none" stroke="currentColor"
                className="text-teal" strokeWidth="1.2" />
            </svg>
          </div>
        );
      })}
    </div>
  );
}

export function PresetLibrary({ clip, clipLocal, busy, stage }: {
  clip: TimelineClip;
  clipLocal: number;
  busy: boolean;
  stage: (ops: AnimOp[]) => void;
}) {
  const project = useApp((s) => s.currentProject());
  const pid = project?.id ?? "";
  const [lib, setLib] = useState<{ items: AnimPreset[]; total: number;
    categories: string[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [scope, setScope] = useState<"" | "builtin" | "project"
    | "shared">("");
  const [favOnly, setFavOnly] = useState(false);
  const [open, setOpen] = useState(false);

  const [applyFor, setApplyFor] = useState<AnimPreset | null>(null);
  const [manageFor, setManageFor] = useState<AnimPreset | null>(null);
  const [captureOpen, setCaptureOpen] = useState(false);
  const dlgRef = useRef<HTMLDivElement>(null);
  const seq = useRef(0);

  const refresh = useCallback(async (f?: PresetFilters) => {
    if (!pid) return;
    const s = ++seq.current;
    try {
      const l = await fetchPresets(pid, f ?? {
        q: q || undefined, category: category || undefined,
        scope: scope || undefined,
        favorite: favOnly || undefined, limit: 100 });
      if (s === seq.current) setLib(l);
    } catch (e) {
      if (s === seq.current) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }
  }, [pid, q, category, scope, favOnly]);
  useEffect(() => {
    if (open) void refresh();
  }, [open, refresh]);

  const doLibCmd = async (
    type: Parameters<typeof presetCommand>[1],
    payload: Record<string, unknown>) => {
    setError(null);
    try {
      await presetCommand(pid, type, payload);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setApplyFor(null); setManageFor(null); setCaptureOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    dlgRef.current?.querySelector<HTMLElement>("input,select,button")
      ?.focus();
  }, [applyFor, manageFor, captureOpen]);

  if (!open) {
    return (
      <div className="mt-2">
        <button className={BTN} onClick={() => setOpen(true)}
          data-testid="preset-library-open"
          aria-label="Open the animation preset library">
          Presets…
        </button>
      </div>
    );
  }

  return (
    <div className="mt-2 rounded border border-line bg-panel p-2 text-[11px]"
      data-testid="preset-library">
      <div className="flex flex-wrap items-center gap-1">
        <span className="text-[10px] font-semibold uppercase text-faint">
          Preset library</span>
        <input value={q} onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && void refresh()}
          placeholder="search…" aria-label="Search presets"
          className={INPUT} />
        <select value={category}
          onChange={(e) => setCategory(e.target.value)}
          aria-label="Filter by category" className={INPUT}>
          <option value="">all categories</option>
          {(lib?.categories ?? []).map((c) => (
            <option key={c} value={c}>{c}</option>))}
        </select>
        <select value={scope}
          onChange={(e) =>
            setScope(e.target.value as typeof scope)}
          aria-label="Filter by scope" className={INPUT}>
          <option value="">all scopes</option>
          <option value="builtin">built-in</option>
          <option value="project">project</option>
          <option value="shared">shared</option>
        </select>
        <label className="text-muted">
          <input type="checkbox" checked={favOnly}
            onChange={(e) => setFavOnly(e.target.checked)}
            aria-label="Favorites only" /> favorites
        </label>
        <button className={BTN} onClick={() => void refresh()}
          aria-label="Apply filters">filter</button>
        <button className={BTN} disabled={busy}
          onClick={() => setCaptureOpen(true)}
          aria-label="Capture this clip's animation as a preset">
          Capture…
        </button>
        <button className={BTN} onClick={() => setOpen(false)}
          aria-label="Close the preset library">close</button>
      </div>
      {error && (
        <p role="alert" className="mt-1 text-red-300">{error}</p>)}
      <ul className="mt-1 max-h-56 space-y-1 overflow-y-auto"
        aria-label="Presets">
        {(lib?.items ?? []).map((p) => (
          <li key={p.id} className="rounded border border-line bg-card p-1.5">
            <div className="flex items-center gap-1.5">
              <button className={BTN} aria-label={
                  `${p.favorite ? "Unfavorite" : "Favorite"} ${p.name}`}
                onClick={() => void doLibCmd("anim.preset.favorite", {
                  preset_id: p.id, favorite: !p.favorite,
                  ...(p.scope === "builtin" ? {}
                    : { revision: p.revision }) })}>
                {p.favorite ? "★" : "☆"}
              </button>
              <strong className="text-fg">{p.name}</strong>
              <span className="rounded border border-line px-1 text-[9px] text-faint">
                {p.category}</span>
              <span className="rounded border border-line px-1 text-[9px] text-faint">
                {p.scope}</span>
              {p.template.channels.some((c) => c.keys.some(
                (k) => k.interp === "bezier")) && (
                <span className="rounded border border-amber/40 px-1 text-[9px] text-amber-300"
                  title={p.template.compatibility.notes ??
                    "contains advanced curves — rendered by the "
                      + "evaluated-frame export path"}>
                  advanced curve</span>)}
              <span className="ml-auto flex gap-1">
                <button className={BTN} disabled={busy}
                  onClick={() => { setApplyFor(p); setManageFor(null); }}
                  aria-label={`Apply ${p.name}`}>Apply…</button>
                <button className={BTN}
                  onClick={() => { setManageFor(p); setApplyFor(null); }}
                  aria-label={`Manage ${p.name}`}>⋯</button>
              </span>
            </div>
            <p className="mt-0.5 text-[10px] text-faint">{p.description}</p>
            {manageFor?.id === p.id && (
              <ManageDialog preset={p} dlgRef={dlgRef}
                onClose={() => setManageFor(null)}
                onCmd={doLibCmd} />)}
            {applyFor?.id === p.id && (
              <ApplyDialog preset={p} clip={clip} clipLocal={clipLocal}
                busy={busy} dlgRef={dlgRef}
                onClose={() => setApplyFor(null)}
                onStage={(ops) => { stage(ops); setApplyFor(null); }} />)}
          </li>
        ))}
        {lib && lib.items.length === 0 && (
          <li className="text-faint">no presets match the filters</li>)}
      </ul>
      {captureOpen && (
        <CaptureDialog clip={clip} dlgRef={dlgRef}
          onClose={() => setCaptureOpen(false)}
          onCmd={async (payload) => {
            await doLibCmd("anim.preset.create", payload);
            setCaptureOpen(false);
          }} />)}
    </div>
  );
}

/* ── apply dialog (guided defaults + professional surface) ──────── */

function ApplyDialog({ preset, clip, clipLocal, busy, dlgRef, onClose,
                       onStage }: {
  preset: AnimPreset;
  clip: TimelineClip;
  clipLocal: number;
  busy: boolean;
  dlgRef: React.RefObject<HTMLDivElement | null>;
  onClose: () => void;
  onStage: (ops: AnimOp[]) => void;
}) {
  const [atFrame, setAtFrame] = useState(String(Math.max(0, clipLocal)));
  const [duration, setDuration] = useState(
    String(preset.template.duration.frames));
  const [direction, setDirection] = useState<"forward" | "reverse">(
    "forward");
  const [intensity, setIntensity] = useState("1");
  const [round, setRound] = useState(false);
  const [replace, setReplace] = useState(false);
  const [params, setParams] = useState<Record<string, string>>(() =>
    Object.fromEntries(preset.template.params.map(
      (p) => [p.name, String(p.default)])));
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [issue, setIssue] = useState<string | null>(null);

  const boundParams = Object.fromEntries(
    Object.entries(params).map(([k, v]) => [k, Number(v)]));

  const stageApply = () => {
    const af = Number(atFrame), dur = Number(duration),
      inten = Number(intensity);
    const probs: string[] = [];
    if (!Number.isInteger(af) || af < 0) {
      probs.push("placement must be a non-negative integer frame");
    }
    if (!Number.isInteger(dur) || dur < 1) {
      probs.push("duration must be a positive integer frame count");
    }
    if (!Number.isFinite(inten) || inten <= 0 || inten > 4) {
      probs.push("intensity must be in (0, 4]");
    }
    for (const p of preset.template.params) {
      const v = Number(params[p.name]);
      if (!Number.isFinite(v)) probs.push(`${p.name} must be numeric`);
      else {
        if (p.minimum !== undefined && v < p.minimum) {
          probs.push(`${p.name} below its minimum ${p.minimum}`);
        }
        if (p.maximum !== undefined && v > p.maximum) {
          probs.push(`${p.name} above its maximum ${p.maximum}`);
        }
      }
    }
    if (probs.length) { setIssue(probs.join("; ")); return; }
    const overrides = Object.fromEntries(
      Object.entries(boundParams).filter(([k, v]) =>
        v !== preset.template.params.find((p) => p.name === k)
          ?.default));
    onStage([opPresetApply(clip.id, {
      presetId: preset.id, atFrame: af, duration: dur,
      intensity: inten, direction,
      ...(round ? { rounding: "round" } : {}),
      ...(replace ? { replace: true } : {}),
      ...(Object.keys(overrides).length ? { params: overrides } : {}),
      ...(excluded.size ? { excludeParams: [...excluded] } : {}),
      presetRevision: preset.revision })]);
  };

  return (
    <div ref={dlgRef} className={DLG} data-testid="preset-apply-dialog">
      <div className="flex flex-wrap items-end gap-2">
        <label>at frame
          <input className={INPUT} value={atFrame}
            onChange={(e) => setAtFrame(e.target.value)}
            aria-label="Placement frame (clip-local)" /></label>
        <label>duration f
          <input className={INPUT} value={duration}
            onChange={(e) => setDuration(e.target.value)}
            aria-label="Duration in frames" /></label>
        <label>direction
          <select className={INPUT} value={direction}
            onChange={(e) => setDirection(
              e.target.value as typeof direction)}
            aria-label="Direction">
            <option value="forward">forward</option>
            <option value="reverse">reverse</option>
          </select></label>
        <label>intensity
          <input className={INPUT} value={intensity}
            onChange={(e) => setIntensity(e.target.value)}
            aria-label="Intensity (0–4)" /></label>
        <label className="text-muted">
          <input type="checkbox" checked={round}
            onChange={(e) => setRound(e.target.checked)}
            aria-label="Adopt reviewed nearest-frame placement" />
          {" "}round</label>
        <label className="text-muted">
          <input type="checkbox" checked={replace}
            onChange={(e) => setReplace(e.target.checked)}
            aria-label="Displace colliding keys" /> replace</label>
      </div>
      {preset.template.params.length > 0 && (
        <div className="mt-1.5 flex flex-wrap items-end gap-2"
          data-testid="preset-params">
          {preset.template.params.map((p) => (
            <label key={p.name}>{p.name}
              <input className={INPUT} value={params[p.name]}
                onChange={(e) => setParams(
                  { ...params, [p.name]: e.target.value })}
                aria-label={`Parameter ${p.name}` +
                  (p.semantic ? ` — ${p.semantic}` : "")}
                title={p.semantic ??
                  `${p.name} (default ${p.default}` +
                  `${p.minimum !== undefined ? `, ≥ ${p.minimum}` : ""}` +
                  `${p.maximum !== undefined ? `, ≤ ${p.maximum}` : ""}` +
                  ")"} /></label>))}
        </div>)}
      {preset.template.channels.length > 1 && (
        <div className="mt-1.5 flex flex-wrap gap-2"
          data-testid="preset-exclude">
          {preset.template.channels.map((c) => (
            <label key={c.param} className="text-muted">
              <input type="checkbox"
                checked={excluded.has(c.param)}
                onChange={(e) => {
                  const n = new Set(excluded);
                  if (e.target.checked) n.add(c.param);
                  else n.delete(c.param);
                  setExcluded(n);
                }}
                aria-label={`Exclude ${c.param} (preserve existing ` +
                  "animation on it)"} />
              {" "}skip {c.param}</label>))}
        </div>)}
      <Schematic preset={preset} params={boundParams} />
      {issue && <p role="alert" className="mt-1 text-red-300">{issue}</p>}
      <div className="mt-1.5 flex gap-1">
        <button className={BTN} disabled={busy} onClick={stageApply}
          aria-label={`Stage ${preset.name} for preview`}>
          Stage apply</button>
        <button className={BTN} onClick={onClose}
          aria-label="Cancel applying">Cancel (Esc)</button>
      </div>
    </div>
  );
}

/* ── capture dialog (explicit selection → independent definition) ── */

function CaptureDialog({ clip, dlgRef, onClose, onCmd }: {
  clip: TimelineClip;
  dlgRef: React.RefObject<HTMLDivElement | null>;
  onClose: () => void;
  onCmd: (payload: Record<string, unknown>) => Promise<void>;
}) {
  const channels = (clip.animation?.channels ?? [])
    .filter((c) => c.time_domain === "clip_local" && c.keys.length);
  const [name, setName] = useState("");
  const [category, setCategory] = useState("general");
  const [description, setDescription] = useState("");
  const [scope, setScope] = useState<"project" | "shared">("project");
  const [picked, setPicked] = useState<Set<string>>(
    () => new Set(channels.map((c) => c.id)));
  const [issue, setIssue] = useState<string | null>(null);
  const save = async () => {
    if (!name.trim()) { setIssue("name is required"); return; }
    if (!picked.size) { setIssue("select at least one channel"); return; }
    await onCmd({
      name: name.trim(), category, description, scope,
      capture: { clip_id: clip.id, channel_ids: [...picked] } });
  };
  return (
    <div ref={dlgRef} className={DLG} data-testid="preset-capture-dialog">
      <p className="text-[10px] text-faint">
        Captures the selected clip_local channels as a reusable preset —
        relative timing, interpolation ownership and tangents preserved;
        the source animation is not modified.</p>
      {!channels.length && (
        <p className="mt-1 text-amber-300">this clip has no capturable
          clip_local keyed channels</p>)}
      <div className="mt-1 flex flex-wrap gap-2"
        data-testid="capture-channels">
        {channels.map((c) => (
          <label key={c.id} className="text-muted">
            <input type="checkbox" checked={picked.has(c.id)}
              onChange={(e) => {
                const n = new Set(picked);
                if (e.target.checked) n.add(c.id); else n.delete(c.id);
                setPicked(n);
              }}
              aria-label={`Capture channel ${c.param}`} />
            {" "}{c.param} ({c.keys.length}k)</label>))}
      </div>
      <div className="mt-1.5 flex flex-wrap items-end gap-2">
        <label>name
          <input className={INPUT} value={name}
            onChange={(e) => setName(e.target.value)}
            aria-label="Preset name" /></label>
        <label>category
          <input className={INPUT} value={category}
            onChange={(e) => setCategory(e.target.value)}
            aria-label="Preset category" /></label>
        <label>scope
          <select className={INPUT} value={scope}
            onChange={(e) =>
              setScope(e.target.value as typeof scope)}
            aria-label="Preset scope">
            <option value="project">project</option>
            <option value="shared">shared</option>
          </select></label>
        <label className="flex-1">description
          <input className="ml-1 w-full rounded border border-line bg-card px-2 py-0.5"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            aria-label="Preset description" /></label>
      </div>
      {issue && <p role="alert" className="mt-1 text-red-300">{issue}</p>}
      <div className="mt-1.5 flex gap-1">
        <button className={BTN} onClick={() => void save()}
          aria-label="Save the captured preset"
          disabled={!channels.length}>Save preset</button>
        <button className={BTN} onClick={onClose}
          aria-label="Cancel capture">Cancel (Esc)</button>
      </div>
    </div>
  );
}

/* ── manage dialog (rename / duplicate / delete; revision-pinned) ── */

function ManageDialog({ preset, dlgRef, onClose, onCmd }: {
  preset: AnimPreset;
  dlgRef: React.RefObject<HTMLDivElement | null>;
  onClose: () => void;
  onCmd: (type: Parameters<typeof presetCommand>[1],
          payload: Record<string, unknown>) => Promise<void>;
}) {
  const isBuiltin = preset.scope === "builtin";
  const [name, setName] = useState(preset.name);
  const [category, setCategory] = useState(preset.category);
  const [confirmDel, setConfirmDel] = useState(false);
  return (
    <div ref={dlgRef} className={DLG} data-testid="preset-manage-dialog">
      {isBuiltin ? (
        <p className="text-[10px] text-faint">Built-in presets are
          immutable — duplicate to create an editable copy.</p>
      ) : (
        <div className="flex flex-wrap items-end gap-2">
          <label>name
            <input className={INPUT} value={name}
              onChange={(e) => setName(e.target.value)}
              aria-label="Rename preset" /></label>
          <label>category
            <input className={INPUT} value={category}
              onChange={(e) => setCategory(e.target.value)}
              aria-label="Preset category" /></label>
          <button className={BTN}
            onClick={() => void onCmd("anim.preset.update", {
              preset_id: preset.id, revision: preset.revision,
              name, category })}
            aria-label="Save preset metadata">Save</button>
        </div>)}
      <div className="mt-1.5 flex flex-wrap gap-1">
        <button className={BTN}
          onClick={() => void onCmd("anim.preset.duplicate", {
            preset_id: preset.id }).then(onClose)}
          aria-label={`Duplicate ${preset.name}`}>Duplicate</button>
        {!isBuiltin && (
          confirmDel ? (
            <>
              <button className={clsx(BTN, "border-red-500/50 text-red-300")}
                onClick={() => void onCmd("anim.preset.delete", {
                  preset_id: preset.id,
                  revision: preset.revision }).then(onClose)}
                aria-label={`Confirm delete ${preset.name}`}>
                Confirm delete</button>
              <button className={BTN} onClick={() => setConfirmDel(false)}
                aria-label="Cancel delete">Cancel</button>
            </>
          ) : (
            <button className={BTN} onClick={() => setConfirmDel(true)}
              aria-label={`Delete ${preset.name}`}>Delete…</button>
          ))}
        <button className={BTN} onClick={onClose}
          aria-label="Close manage">Close (Esc)</button>
      </div>
    </div>
  );
}
