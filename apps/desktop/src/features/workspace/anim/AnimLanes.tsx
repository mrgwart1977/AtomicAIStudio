import { useCallback, useMemo, useRef, useState } from "react";
import clsx from "clsx";
import type { TimelineClip, TimelineDetail } from "../../../api/types";
import { clipTlEnd, fmtTc, tickInterval } from "../timelineMath";
import { INTERP_MODES, PARAMS } from "./animEval";
import {
  opAnimDelete, opAnimInterp, type AnimOp,
} from "./animBridge";
import {
  collisionAt, interpGlyph, laneViews, moveOps, movePlan, snapFrame,
  type LaneKeyView,
} from "./laneModel";

/** AVEP-1-I5 — interactive graphical animation lanes.
 *
 * One shared clip-local ruler with the playhead scrubber, horizontal
 * zoom/scroll, and the eight canonical parameter lanes. Keyframe
 * markers show their interpolation mode; pointer and keyboard gestures
 * move keys through a TRANSIENT ghost only — releasing/confirming a
 * gesture turns it into a governed proposal (preview → approval →
 * commit) via the onStage callback. No pointer movement commits
 * mutations or fires backend requests. Escape discards only the
 * uncommitted gesture; keys outside the clip extent (retained) and
 * keys without a clip-local coordinate stay visible and editable. */

export interface KeyRef { channelId: string; keyId: string; param: string }

interface Ghost {
  /** keys participating in the transient move */
  keys: LaneKeyView[];
  /** display-frame delta applied to every member (relative offsets
   *  preserved) */
  delta: number;
  /** whether the anchor snapped onto a key/edge */
  snapped: boolean;
}

const DOMAIN_SHORT: Record<string, string> = {
  clip_local: "clip-local", source_content: "source",
  composition: "comp", normalized: "norm",
};

export function AnimLanes({
  clip, detail, clipLocal, extent, selKeys, onSelectKeys,
  onPlayhead, onStage, busy, onIssue, evaluatedValue,
}: {
  clip: TimelineClip;
  detail: TimelineDetail;
  clipLocal: number;
  extent: number;           // clip-local extent in frames (float ok)
  selKeys: KeyRef[];
  onSelectKeys: (keys: KeyRef[], focus: KeyRef | null) => void;
  onPlayhead: (tlFrame: number) => void;
  /** Stage a governed proposal: ops + human label. The parent previews
   * them — nothing here commits. */
  onStage: (ops: AnimOp[], label: string) => void;
  busy: boolean;
  onIssue: (msg: string) => void;
  evaluatedValue: (param: string) => number | undefined;
}) {
  const lanes = useMemo(
    () => laneViews(clip, detail, extent), [clip, detail, extent]);
  const channels = clip.animation?.channels ?? [];
  const byId = useMemo(
    () => new Map(channels.map((c) => [c.id, c])), [channels]);

  const [ppf, setPpf] = useState(8);
  const [ghost, setGhost] = useState<Ghost | null>(null);
  const dragRef = useRef<{
    keyIds: string[]; anchor: LaneKeyView; startX: number; delta: number;
  } | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const width = Math.max(240, Math.ceil((extent + 8) * ppf));
  const interval = tickInterval(detail, ppf);
  const ticks: number[] = [];
  for (let f = 0; f <= Math.ceil(extent); f += interval) ticks.push(f);

  /** Snap targets: 0, extent end, and every OTHER key's displayed
   * position (all params — visual alignment aid). */
  const snapTargets = useMemo(() => {
    const pts = [0, Math.round(extent)];
    for (const l of lanes) {
      for (const k of l.keys) {
        if (k.disp !== null) pts.push(k.disp);
      }
    }
    return pts;
  }, [lanes, extent]);

  const isSel = (k: LaneKeyView) =>
    selKeys.some((s) => s.keyId === k.keyId);

  const select = (k: LaneKeyView, additive: boolean) => {
    const ref: KeyRef =
      { channelId: k.channelId, keyId: k.keyId, param: k.param };
    if (additive) {
      const has = selKeys.some((s) => s.keyId === k.keyId);
      onSelectKeys(has
        ? selKeys.filter((s) => s.keyId !== k.keyId)
        : [...selKeys, ref], has ? null : ref);
    } else {
      onSelectKeys([ref], ref);
    }
  };

  /** Convert a finished ghost into a governed proposal — called on
   * pointer release or Enter. Reports unmappable members; stages only
   * the resolvable ops. */
  const finishGhost = useCallback((g: Ghost) => {
    const plan = movePlan(clip, detail, g.keys, channels, g.delta);
    for (const i of plan.issues) onIssue(i);
    // Collision disclosure — checked here for honest UX; the preview
    // remains the authority and still refuses when replace is unset.
    for (const m of plan.moved) {
      const ch = byId.get(m.channelId);
      const hit = ch ? collisionAt(ch, m.keyId, m.stored) : null;
      if (hit) {
        onIssue(`key ${m.keyId} would collide with ${hit} at ` +
          `${m.param} frame ${m.coord} — move it elsewhere or ` +
          "approve displacement in a numeric edit");
      }
    }
    const free = plan.moved.filter((m) => {
      const ch = byId.get(m.channelId);
      return ch ? collisionAt(ch, m.keyId, m.stored) === null : false;
    });
    setGhost(null);
    if (free.length) {
      onStage(moveOps(clip.id, free),
        `move ${free.length} keyframe${free.length === 1 ? "" : "s"}`);
    }
  }, [clip, detail, channels, byId, onIssue, onStage]);

  /* ── pointer dragging (transient until release) ──────────────── */

  const beginDrag = (e: React.PointerEvent, anchor: LaneKeyView) => {
    if (busy || anchor.disp === null) return;
    // A plain press on an unselected key selects it first; dragging a
    // selected key moves the whole selection (relative offsets kept).
    const members = isSel(anchor)
      ? lanes.flatMap((l) => l.keys).filter((k) => isSel(k))
      : [anchor];
    dragRef.current = {
      keyIds: members.map((k) => k.keyId), anchor, startX: e.clientX,
      delta: 0 };
    (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
  };

  const moveDrag = (e: React.PointerEvent) => {
    const d = dragRef.current;
    if (!d) return;
    const rawDelta = (e.clientX - d.startX) / ppf;
    // Snap the ANCHOR to key positions/edges; the whole selection
    // keeps relative offsets by sharing the anchor's resolved delta.
    const snapped = snapFrame(
      (d.anchor.disp ?? 0) + rawDelta,
      snapTargets.filter((t) => t !== d.anchor.disp),
      Math.max(1, 6 / ppf));
    const delta = snapped.frame - (d.anchor.disp ?? 0);
    d.delta = delta;
    setGhost({ keys: dragMembers(d), delta, snapped: snapped.snappedTo === "key" });
  };

  const dragMembers = (
    d: { keyIds: string[] } | null,
  ): LaneKeyView[] => {
    if (!d) return [];
    return lanes.flatMap((l) => l.keys)
      .filter((k) => d.keyIds.includes(k.keyId));
  };

  const endDrag = (e: React.PointerEvent, anchor: LaneKeyView) => {
    const d = dragRef.current;
    dragRef.current = null;
    if (!d) return;
    const additive = e.ctrlKey || e.metaKey;
    if (d.delta === 0) {
      setGhost(null);
      select(anchor, additive);
      return;
    }
    finishGhost({ keys: dragMembers(d), delta: d.delta, snapped: false });
  };

  /* ── keyboard editing (same governed outcome) ────────────────── */

  const keyKeyDown = (e: React.KeyboardEvent, anchor: LaneKeyView) => {
    if (e.key === "Escape") {
      if (ghost) { setGhost(null); e.stopPropagation(); }
      else if (selKeys.length) { onSelectKeys([], null); e.stopPropagation(); }
      return;
    }
    if (!isSel(anchor) || anchor.disp === null) return;
    const step = e.shiftKey ? 10 : 1;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      const d = (e.key === "ArrowRight" ? step : -step)
        + (ghost?.delta ?? 0);
      setGhost({ keys: lanes.flatMap((l) => l.keys).filter((k) => isSel(k)),
        delta: d, snapped: false });
    } else if (e.key === "Enter" && ghost) {
      e.preventDefault();
      finishGhost(ghost);
    } else if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      const sels = selKeys.map((s) => ({ ...s }));
      if (sels.length) onDeleteKeys(sels);
    }
  };

  const onDeleteKeys = (refs: KeyRef[]) => {
    const ops: AnimOp[] = refs.map((r) => opAnimDelete(clip.id, {
      channelId: r.channelId, keyId: r.keyId }));
    onStage(ops, `delete ${refs.length} keyframe${refs.length === 1 ? "" : "s"}`);
  };

  /* ── compatible multi-key editing (numeric Δ, shared interp) ── */

  const [deltaDraft, setDeltaDraft] = useState("0");
  const selectedViews = useMemo(
    () => lanes.flatMap((l) => l.keys).filter((k) => isSel(k)),
    [lanes, selKeys]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Stage a multi-key move preserving relative offsets — the same
   * movePlan resolution as a finished drag gesture: unmappable or
   * colliding members are reported and left out, never dropped
   * silently. */
  const stageDeltaMove = () => {
    const d = parseInt(deltaDraft, 10);
    if (!Number.isInteger(d) || d === 0) {
      onIssue("enter a nonzero whole-frame offset to move by");
      return;
    }
    const plan = movePlan(clip, detail, selectedViews, channels, d);
    for (const i of plan.issues) onIssue(i);
    const free = plan.moved.filter((m) => {
      const ch = byId.get(m.channelId);
      const hit = ch ? collisionAt(ch, m.keyId, m.stored) : null;
      if (hit) {
        onIssue(`key ${m.keyId} would collide with ${hit} at ` +
          `${m.param} frame ${m.coord} — move it elsewhere or ` +
          "approve displacement in a single-key numeric edit");
      }
      return ch ? hit === null : false;
    });
    if (free.length) {
      onStage(moveOps(clip.id, free),
        `move ${free.length} keyframes ${d > 0 ? "+" : ""}${d}f`);
    }
  };

  const stageInterpAll = (interp: string) => {
    const ops = selKeys.map((s) => opAnimInterp(clip.id, {
      channelId: s.channelId, keyId: s.keyId, interp }));
    onStage(ops, `set ${ops.length} keyframe${ops.length === 1 ? "" : "s"} to ${interp}`);
  };

  /* ── ruler scrub ─────────────────────────────────────────────── */

  const rulerScrub = (e: React.PointerEvent) => {
    const el = e.currentTarget as HTMLElement;
    el.setPointerCapture?.(e.pointerId);
    const seek = (ev: { clientX: number }) => {
      const r = el.getBoundingClientRect();
      const x = (ev.clientX - r.left);
      const f = Math.max(0, Math.round(x / ppf));
      onPlayhead(clip.start_frames + f);
    };
    seek(e);
    const move = (ev: PointerEvent) => seek(ev);
    const up = () => {
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", up);
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", up);
  };

  const fitZoom = () => {
    const el = scrollRef.current;
    if (!el) return;
    const w = el.clientWidth - 120;
    if (w > 0 && extent > 0) setPpf(Math.max(0.5, Math.min(64, w / extent)));
  };

  const ghostFor = (k: LaneKeyView) =>
    ghost && ghost.keys.some((g) => g.keyId === k.keyId) ? ghost.delta : 0;

  const outsideKeys = lanes.flatMap((l) =>
    l.keys.filter((k) => k.disp === null || !k.inClip)
      .map((k) => ({ ...k, laneEditable: l.editable })));

  return (
    <div className="rounded border border-line bg-panel/40 p-2"
      data-testid="anim-graph">
      {/* toolbar */}
      <div className="flex flex-wrap items-center gap-1 text-[10px] text-muted">
        <span className="font-semibold uppercase tracking-wide text-faint">
          Keyframe lanes
        </span>
        <span className="ml-auto flex items-center gap-1">
          <button onClick={() => setPpf((p) => Math.max(0.5, p / 1.5))}
            aria-label="Zoom out"
            className="rounded border border-line px-1.5 py-0.5 hover:text-fg">−</button>
          <button onClick={() => setPpf((p) => Math.min(64, p * 1.5))}
            aria-label="Zoom in"
            className="rounded border border-line px-1.5 py-0.5 hover:text-fg">＋</button>
          <button onClick={fitZoom}
            className="rounded border border-line px-1.5 py-0.5 hover:text-fg">fit</button>
          <span className="text-faint">{ppf.toFixed(1)} px/f</span>
        </span>
        <span className="ml-2 text-faint" aria-label="Legend">
          ■ hold · ◆ linear · ◈ ease in/out · ∿ bezier
        </span>
      </div>

      <div ref={scrollRef} className="mt-1 overflow-x-auto">
        <div style={{ width }} className="min-w-full">
          {/* frame ruler — click/drag scrubs the shared playhead */}
          <div className="relative h-7 cursor-ew-resize select-none border-b border-line"
            onPointerDown={rulerScrub}
            role="slider" aria-label="Frame ruler — drag to move the playhead"
            aria-valuenow={clipLocal} aria-valuemin={0}
            aria-valuemax={Math.ceil(extent)}
            tabIndex={0}
            onKeyDown={(e) => {
              const step = e.shiftKey ? 10 : 1;
              if (e.key === "ArrowLeft") onPlayhead(
                clip.start_frames + Math.max(0, clipLocal - step));
              if (e.key === "ArrowRight") onPlayhead(
                clip.start_frames + Math.min(Math.ceil(extent), clipLocal + step));
            }}
            data-testid="lane-ruler">
            {ticks.map((f) => (
              <span key={f}
                className="absolute top-0 border-l border-line/70 pl-0.5 text-[9px] text-faint"
                style={{ left: f * ppf }}>
                {f}f <span className="text-faint/60">{fmtTc(f, detail)}</span>
              </span>
            ))}
            <span className="absolute bottom-0 right-0 pr-0.5 text-[9px] text-faint">
              clip-local frames · tl {clip.start_frames}–{clipTlEnd(clip, detail)}f
            </span>
          </div>

          {/* parameter lanes */}
          {lanes.map((lane) => {
            const ch = lane.channel;
            return (
              <div key={lane.param}
                className={clsx("relative h-7 border-b border-line/40",
                  ch && !ch.enabled && "opacity-55")}
                data-testid={`glane-${lane.param}`}>
                <div className="absolute left-0 top-0 z-10 flex h-full w-24 items-center gap-1 bg-panel/80 pl-1">
                  <span className="truncate font-mono text-[10px] text-fg">
                    {lane.param}
                  </span>
                  <span className="text-[8px] text-faint">
                    {ch
                      ? `${DOMAIN_SHORT[ch.time_domain] ?? ch.time_domain}` +
                        `${ch.enabled ? "" : " · off"}`
                      : "static"}
                  </span>
                </div>
                <div className="absolute inset-0 left-24"
                  onDoubleClick={(e) => {
                    // anim.set is param-scoped — a lane with no channel
                    // authors its first keyframe and the channel row
                    // arrives with the governed commit.
                    if (busy || (ch && !lane.editable)) return;
                    const r = (e.currentTarget as HTMLElement)
                      .getBoundingClientRect();
                    const f = snapFrame((e.clientX - r.left) / ppf,
                      snapTargets, Math.max(1, 6 / ppf)).frame;
                    onStage([{
                      op: "anim.set", clip_id: clip.id, param: lane.param,
                      frame: f, frame_domain: "clip_local",
                      value: evaluatedValue(lane.param)
                        ?? PARAMS[lane.param].default,
                      interp: "linear" }],
                      `add a ${lane.param} keyframe at frame ${f}`);
                  }}
                  title={lane.editable
                    ? "double-click to add a keyframe here"
                    : undefined}>
                  {/* playhead line */}
                  <span className="pointer-events-none absolute top-0 h-full border-l border-teal/60"
                    style={{ left: Math.max(0, clipLocal) * ppf }} aria-hidden />
                  {lane.keys.map((k) => {
                    if (k.disp === null || !k.inClip) return null;
                    const g = interpGlyph(k.interp);
                    const dg = ghostFor(k);
                    const left = (k.disp + dg) * ppf;
                    return (
                      <button key={k.keyId}
                        type="button"
                        disabled={!lane.editable || busy}
                        onPointerDown={(e) => beginDrag(e, k)}
                        onPointerMove={moveDrag}
                        onPointerUp={(e) => endDrag(e, k)}
                        onKeyDown={(e) => keyKeyDown(e, k)}
                        aria-pressed={isSel(k)}
                        aria-label={`${lane.param} keyframe ${k.keyId} at ` +
                          `frame ${k.coord} = ${k.value} (${g.label})` +
                          (isSel(k) ? " — selected" : "") +
                          " — drag or use arrow keys to move, Enter to confirm, Delete to remove"}
                        title={`${k.keyId} · ${ch!.time_domain === "source_content" ? "src" : "cl"} ${k.coord}f → ${k.value} · ${g.label}`}
                        className={clsx(
                          "absolute top-0.5 z-10 -translate-x-1/2 rounded-sm px-0.5 text-[11px] leading-5 outline-none focus-visible:ring-1 focus-visible:ring-teal",
                          dg !== 0
                            ? "border border-dashed border-teal text-teal"
                            : isSel(k)
                              ? "bg-teal text-ink"
                              : "text-teal hover:bg-teal/20")}
                        style={{ left }}>
                        {g.glyph}
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* retained keys — outside the clip extent or unmappable */}
      {outsideKeys.length > 0 && (
        <div className="mt-1 rounded border border-line/60 bg-card px-2 py-1"
          data-testid="outside-keys">
          <span className="text-[9px] uppercase tracking-wide text-faint">
            Outside clip extent — retained
          </span>
          <div className="mt-0.5 flex flex-wrap gap-1">
            {outsideKeys.map((k) => {
              const g = interpGlyph(k.interp);
              return (
                <button key={k.keyId}
                  type="button"
                  disabled={!k.laneEditable || busy}
                  onClick={(e) => select(k, e.ctrlKey || e.metaKey)}
                  aria-pressed={isSel(k)}
                  title={`${k.keyId} · ${k.coord !== null ? `${k.coord}f` : "no clip-local coordinate"} → ${k.value} · ${g.label} (outside clip extent — retained)`}
                  className={clsx(
                    "rounded border px-1.5 py-0.5 text-[10px]",
                    isSel(k)
                      ? "border-teal bg-teal/10 text-teal"
                      : "border-line text-faint hover:text-muted")}>
                  {g.glyph} {k.param} @{k.coord ?? "—"}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* transient gesture state — never a commit */}
      {ghost && ghost.delta !== 0 && (
        <p className="mt-1 text-[10px] text-teal" data-testid="ghost-note">
          Moving {ghost.keys.length} key{ghost.keys.length === 1 ? "" : "s"}
          {" "}{ghost.delta > 0 ? "+" : ""}{ghost.delta}f — release or press
          Enter to review the change; Esc cancels.
        </p>
      )}
      {selKeys.length > 1 && !ghost && (
        <div className="mt-1 flex flex-wrap items-center gap-1 rounded border border-line/60 bg-card px-2 py-1"
          data-testid="multikeys-bar">
          <span className="text-[10px] text-muted">
            {selKeys.length} keyframes selected — drag any of them
            (relative offsets preserved) or:
          </span>
          <label className="flex items-center gap-1 text-[10px] text-faint">
            move by
            <input type="number" value={deltaDraft}
              onChange={(e) => setDeltaDraft(e.target.value)}
              aria-label="Move selected keyframes by frames"
              className="w-14 rounded border border-line bg-panel px-1 py-0.5" />
            f
          </label>
          <button disabled={busy} onClick={stageDeltaMove}
            className="rounded border border-line px-1.5 py-0.5 text-[10px] text-muted hover:text-teal disabled:opacity-40">
            apply Δ
          </button>
          <select aria-label="Interpolation for selected keyframes"
            defaultValue="" disabled={busy}
            onChange={(e) => {
              if (e.target.value) stageInterpAll(e.target.value);
              e.target.value = "";
            }}
            className="rounded border border-line bg-panel px-1 py-0.5 text-[10px] text-muted">
            <option value="" disabled>interp…</option>
            {INTERP_MODES.map((m) =>
              <option key={m} value={m}>{m} selected</option>)}
          </select>
          <button disabled={busy}
            onClick={() => onDeleteKeys(selKeys.map((s) => ({ ...s })))}
            className="rounded border border-red-500/40 px-1.5 py-0.5 text-[10px] text-red-300 disabled:opacity-40">
            delete…
          </button>
          <span className="text-[9px] text-faint">Esc clears the selection</span>
        </div>
      )}
    </div>
  );
}
