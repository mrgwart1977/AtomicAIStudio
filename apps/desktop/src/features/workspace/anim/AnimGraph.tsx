import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import clsx from "clsx";
import type { TimelineClip, TimelineDetail } from "../../../api/types";
import { fmtTc, tickInterval } from "../timelineMath";
import { PARAMS, type Keyframe } from "./animEval";
import {
  collisionAt, interpGlyph, movePlan, snapFrame, type LaneKeyView,
} from "./laneModel";
import {
  opAnimCurve, opAnimDelete, opAnimMove, opAnimSet, type AnimOp,
} from "./animBridge";
import {
  channelCurve, dispToChannelFrame, fitValueRange, fmtValue,
  frameToX, groupOfParam, handleInfo, keysInValueRect, niceStep,
  tipToTangent, unitOfParam, UNIT_GROUPS, valueBoundIssue,
  valueTicks, valueToY, yToValue, type ChannelCurve, type GraphKey,
  type UnitGroup, type ValueRange,
} from "./graphModel";
import type { KeyRef } from "./AnimLanes";

/** AVEP-2-I2 — professional curve graph for the Animation workspace.
 *
 * Value-versus-time over the SHARED clip-local ruler/playhead — one
 * sub-lane per unit family (px / × / ° / 0–1) so incompatible units
 * never share an axis. Curves are sampled from the canonical resolved
 * geometry (bezier drawn as the resolved parametric cubic, hold steps
 * drawn as real discontinuities); every persistent edit stages a
 * governed proposal through onStage — pointer gestures only move a
 * transient ghost. Escape discards the gesture; nothing commits raw.
 * Hidden/retained keys stay listed and selectable; tangent handles
 * convert graph-space tips through the domain mapping into canonical
 * (s, w) — never raw screen pixels. */

const PARAM_COLORS: Record<string, string> = {
  pos_x: "#5ac8fa", pos_y: "#4cd7c6",
  scale_x: "#f5a97f", scale_y: "#eed49f",
  rotation_deg: "#c6a0f6",
  anchor_x: "#a6da95", anchor_y: "#8bd5ca",
  opacity: "#f5bde6",
};

interface Props {
  clip: TimelineClip;
  detail: TimelineDetail;
  clipLocal: number;
  extent: number;           // clip-local extent in frames (float ok)
  selKeys: KeyRef[];
  onSelectKeys: (keys: KeyRef[], focus: KeyRef | null) => void;
  onPlayhead: (tlFrame: number) => void;
  /** Stage a governed proposal: ops + human label. Nothing commits. */
  onStage: (ops: AnimOp[], label: string) => void;
  busy: boolean;
  onIssue: (msg: string) => void;
  evaluatedValue: (param: string) => number | undefined;
  /** ops of the pinned pending proposal (pending-vs-committed mark). */
  proposedOps: Array<Record<string, unknown>>;
}

interface Ghost {
  members: GraphKey[];      // keys participating
  dF: number;               // display-frame delta (integer)
  dV: number;               // value delta in the anchor's unit family
  groupId: string;          // unit family the value delta applies to
}
interface HandleGhost {
  channelId: string; keyId: string; side: "in" | "out";
  tipF: number; tipV: number; transition: string;
}
interface Marquee { f0: number; f1: number; v0: number; v1: number;
  groupId: string; additive: boolean }

export function AnimGraph({
  clip, detail, clipLocal, extent, selKeys, onSelectKeys, onPlayhead,
  onStage, busy, onIssue, evaluatedValue, proposedOps,
}: Props) {
  const channels = useMemo(() => clip.animation?.channels ?? [],
    [clip.animation?.channels]);
  const byId = useMemo(() => new Map(channels.map((c) => [c.id, c])),
    [channels]);
  const byParam = useMemo(() => new Map(channels.map((c) => [c.param, c])),
    [channels]);

  /* ── viewport ─────────────────────────────────────────────────── */
  const [view, setView] = useState<{ f0: number; f1: number }>(
    { f0: -2, f1: Math.max(24, Math.ceil(extent)) + 8 });
  const [yAdj, setYAdj] = useState<Record<string, ValueRange>>({});
  const [laneH, setLaneH] = useState(150);
  const [graphW, setGraphW] = useState(800);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    const read = () => {
      if (el.clientWidth > 0) setGraphW(el.clientWidth);
    };
    read();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const span = Math.max(1e-6, view.f1 - view.f0);
  const ppf = graphW / span;
  const X = (disp: number) => frameToX(disp, view.f0, ppf);

  /* ── visibility + sampling ────────────────────────────────────── */
  const [vis, setVis] = useState<Set<string>>(
    () => new Set(channels.filter((c) => c.keys.length > 0)
      .map((c) => c.param)));
  const toggleVis = (p: string) =>
    setVis((v) => {
      const n = new Set(v);
      if (n.has(p)) n.delete(p); else n.add(p);
      return n;
    });

  const curves = useMemo(() => {
    const m = new Map<string, ChannelCurve>();
    for (const ch of channels) {
      m.set(ch.param,
        channelCurve(ch, clip, detail, view.f0 - 4, view.f1 + 4,
          ppf, extent));
    }
    return m;
  }, [channels, clip, detail, view, ppf, extent]);

  /** visible unit groups that have at least one visible param. */
  const groups = useMemo(() =>
    UNIT_GROUPS.filter((g) => g.params.some((p) => vis.has(p))),
    [vis]);

  const autoRange = useCallback((g: UnitGroup): ValueRange =>
    fitValueRange(
      g.params.filter((p) => vis.has(p))
        .map((p) => curves.get(p))
        .filter((c): c is ChannelCurve => !!c)),
    [curves, vis]);
  const rangeOf = useCallback((g: UnitGroup): ValueRange =>
    yAdj[g.id] ?? autoRange(g), [yAdj, autoRange]);

  const [frameSnap, setFrameSnap] = useState(true);
  const [valueSnap, setValueSnap] = useState(false);

  /* ── transient interaction state ──────────────────────────────── */
  const [ghost, setGhost] = useState<Ghost | null>(null);
  const [hGhost, setHGhost] = useState<HandleGhost | null>(null);
  const [marquee, setMarquee] = useState<Marquee | null>(null);
  const dragRef = useRef<{
    kind: "key" | "handle" | "marquee" | "resize";
    startX: number; startY: number;
    anchor?: GraphKey; groupId?: string; side?: "in" | "out";
    keyId?: string; channelId?: string; additive?: boolean;
    transition?: string;
  } | null>(null);

  const pendingKeys = useMemo(() => {
    const s = new Set<string>();
    for (const o of proposedOps) {
      const kid = o.key_id;
      if (typeof kid === "string") s.add(kid);
    }
    return s;
  }, [proposedOps]);

  const isSel = (k: GraphKey) => selKeys.some((s) => s.keyId === k.keyId);
  const focusKey = selKeys.length ? selKeys[selKeys.length - 1] : null;

  const keyRef = (k: GraphKey): KeyRef =>
    ({ channelId: k.channelId, keyId: k.keyId, param: k.param });

  const graphKeyOf = (ref: KeyRef | null): GraphKey | null => {
    if (!ref) return null;
    const c = curves.get(ref.param);
    return c?.keys.find((k) => k.keyId === ref.keyId) ?? null;
  };

  /* ── shared snap targets (edges + every displayed key) ────────── */
  const snapTargets = useMemo(() => {
    const pts = [0, Math.round(extent)];
    for (const c of curves.values()) {
      for (const k of c.keys) {
        if (k.disp !== null) pts.push(k.disp);
      }
    }
    return pts;
  }, [curves, extent]);

  /* ── key gestures: selection + 2D transient drag ─────────────── */

  const beginKeyDrag = (e: React.PointerEvent, k: GraphKey,
                        g: UnitGroup) => {
    if (busy || k.disp === null) return;
    const ref = keyRef(k);
    let members = selKeys;
    if (!isSel(k)) {
      members = e.ctrlKey || e.metaKey ? [...selKeys, ref] : [ref];
      onSelectKeys(members, ref);
    } else if (e.ctrlKey || e.metaKey) {
      members = selKeys.filter((s) => s.keyId !== k.keyId);
      onSelectKeys(members, null);
      return;
    }
    dragRef.current = { kind: "key", startX: e.clientX,
      startY: e.clientY, anchor: k, groupId: g.id };
    (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
  };

  const onKeyMove = (e: React.PointerEvent, g: UnitGroup) => {
    const d = dragRef.current;
    if (!d || d.kind !== "key" || !d.anchor) return;
    const rawF = (e.clientX - d.startX) / ppf;
    const members: GraphKey[] = [];
    for (const s of selKeys) {
      const gk = graphKeyOf(s);
      if (gk && gk.disp !== null) members.push(gk);
    }
    if (!members.some((m) => m.keyId === d.anchor!.keyId)) {
      members.push(d.anchor);
    }
    const anchorRaw = d.anchor.disp! + rawF;
    const snapped = snapFrame(anchorRaw, snapTargets,
      frameSnap ? 6 / ppf : 0);
    const dF = snapped.frame - d.anchor.disp!;
    const r = rangeOf(g);
    const dV = (d.startY - e.clientY) / laneH * (r.v1 - r.v0);
    const dVv = valueSnap
      ? Math.round(dV / niceStep(r.v1 - r.v0, 20))
          * niceStep(r.v1 - r.v0, 20)
      : dV;
    setGhost({ members, dF: Math.round(dF), dV: dVv, groupId: g.id });
  };

  const finishGhost = useCallback((g: Ghost) => {
    setGhost(null);
    const issues: string[] = [];
    const ops: AnimOp[] = [];
    // frame component via the existing governed movePlan
    let moved: Map<string, { stored: number }> | null = null;
    if (g.dF !== 0) {
      const laneKeys: LaneKeyView[] = g.members.map((k) => ({
        channelId: k.channelId, keyId: k.keyId, param: k.param,
        disp: k.disp, coord: k.coord, stored: k.stored,
        value: k.value, interp: k.interp, inClip: k.inClip,
      }));
      const plan = movePlan(clip, detail, laneKeys, channels, g.dF);
      issues.push(...plan.issues);
      moved = new Map(plan.moved.map((m) => [m.keyId, m]));
    }
    for (const k of g.members) {
      const inGroup = groupOfParam(k.param)?.id === g.groupId;
      const newV = inGroup && g.dV !== 0 ? k.value + g.dV : k.value;
      if (inGroup && g.dV !== 0) {
        const bad = valueBoundIssue(k.param, newV);
        if (bad) { issues.push(`key ${k.keyId}: ${bad}`); continue; }
      }
      const mv = moved?.get(k.keyId);
      const stored = mv ? mv.stored : k.stored;
      if (mv) {
        const ch = byId.get(k.channelId);
        const hit = ch ? collisionAt(ch, k.keyId, stored) : null;
        if (hit) {
          issues.push(`key ${k.keyId} would collide with ${hit} ` +
            `at ${k.param} frame ${mv.stored} — move it elsewhere or ` +
            "approve displacement in a numeric edit");
          continue;
        }
        ops.push(opAnimMove(clip.id, {
          channelId: k.channelId, keyId: k.keyId,
          frame: stored, frameDomain: "channel",
          ...(newV !== k.value ? { value: newV } : {}) }));
      } else if (newV !== k.value) {
        ops.push(opAnimSet(clip.id, {
          channelId: k.channelId, keyId: k.keyId, value: newV }));
      }
    }
    for (const i of issues) onIssue(i);
    if (ops.length) {
      onStage(ops,
        `edit ${ops.length} keyframe${ops.length === 1 ? "" : "s"} ` +
        `(Δ${g.dF}f${g.dV !== 0 ? `, Δ${fmtValue(g.members[0]?.param
          ?? "pos_x", g.dV)} ${unitOfParam(g.members[0]?.param
          ?? "pos_x")}` : ""})`);
    }
  }, [clip, detail, channels, byId, onIssue, onStage]);

  const endKeyDrag = () => {
    const d = dragRef.current;
    if (!d || d.kind !== "key") return;
    dragRef.current = null;
    const g = ghost;
    if (!g || (g.dF === 0 && g.dV === 0)) { setGhost(null); return; }
    finishGhost(g);
  };

  /* ── tangent-handle gestures ─────────────────────────────────── */

  const beginHandleDrag = (e: React.PointerEvent, k: GraphKey,
                           side: "in" | "out", mode: string) => {
    if (busy || k.disp === null) return;
    e.stopPropagation();
    const authored = mode === "manual" || mode === "unified";
    dragRef.current = { kind: "handle", startX: e.clientX,
      startY: e.clientY, anchor: k, side, keyId: k.keyId,
      channelId: k.channelId,
      transition: authored ? "" : `${mode}→manual` };
    (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
  };

  const onHandleMove = (e: React.PointerEvent, g: UnitGroup) => {
    const d = dragRef.current;
    if (!d || d.kind !== "handle" || !d.anchor) return;
    const ch = byId.get(d.channelId!);
    if (!ch) return;
    const r = rangeOf(g);
    const el = e.currentTarget as HTMLElement;
    const rect = el.getBoundingClientRect();
    const dispF = view.f0 + (e.clientX - rect.left) / ppf;
    const tipF = dispToChannelFrame(ch, dispF, clip, detail);
    if (tipF === null) return;
    setHGhost({
      channelId: d.channelId!, keyId: d.keyId!, side: d.side!,
      tipF, tipV: yToValue(e.clientY - rect.top, r, laneH),
      transition: d.transition ?? "",
    });
  };

  const endHandleDrag = () => {
    const d = dragRef.current;
    if (!d || d.kind !== "handle") return;
    dragRef.current = null;
    const h = hGhost;
    setHGhost(null);
    if (!h || !d.anchor) return;
    const ch = byId.get(d.channelId!);
    if (!ch) return;
    const cks: Keyframe[] = ch.keys.map((k) => ({
      frame: k.frame, value: k.value,
      interp: k.interp as Keyframe["interp"],
      curve: (k.curve ?? undefined) as Keyframe["curve"],
    }));
    const idx = ch.keys.findIndex((rk) => rk.id === d.keyId);
    if (idx < 0) return;
    const side = d.side!;
    const span = side === "out"
      ? (cks[idx + 1]?.frame ?? 0) - cks[idx].frame
      : cks[idx].frame - (cks[idx - 1]?.frame ?? 0);
    const res = tipToTangent(cks[idx].frame, cks[idx].value,
      h.tipF, h.tipV, side, span,
      handleInfo(cks, idx, side)?.s ?? 0);
    if ("error" in res) { onIssue(res.error); return; }
    const authored = handleInfo(cks, idx, side)?.mode ?? "auto";
    const mode = authored === "unified" ? "unified" : "manual";
    onStage([opAnimCurve(clip.id, {
      channelId: ch.id, keyId: d.keyId!,
      [side]: { mode, s: res.s, w: res.w },
    })], `set ${side}-tangent on ${ch.param} key ${d.keyId}` +
      (d.transition ? ` (${d.transition})` : ""));
  };

  /* ── marquee selection ───────────────────────────────────────── */

  const beginMarquee = (e: React.PointerEvent, g: UnitGroup) => {
    if (busy) return;
    const rect = (e.currentTarget as HTMLElement)
      .getBoundingClientRect();
    const r = rangeOf(g);
    const f = view.f0 + (e.clientX - rect.left) / ppf;
    const v = yToValue(e.clientY - rect.top, r, laneH);
    dragRef.current = { kind: "marquee", startX: e.clientX,
      startY: e.clientY, groupId: g.id,
      additive: e.ctrlKey || e.metaKey };
    setMarquee({ f0: f, f1: f, v0: v, v1: v, groupId: g.id,
      additive: e.ctrlKey || e.metaKey });
    (e.currentTarget as HTMLElement)
      .setPointerCapture?.(e.pointerId);
  };
  const onMarqueeMove = (e: React.PointerEvent, g: UnitGroup) => {
    const d = dragRef.current;
    if (!d || d.kind !== "marquee") return;
    const rect = (e.currentTarget as HTMLElement)
      .getBoundingClientRect();
    const r = rangeOf(g);
    setMarquee((m) => m && {
      ...m, f1: view.f0 + (e.clientX - rect.left) / ppf,
      v1: yToValue(e.clientY - rect.top, r, laneH) });
  };
  const endMarquee = (g: UnitGroup) => {
    const d = dragRef.current;
    if (!d || d.kind !== "marquee") return;
    dragRef.current = null;
    const m = marquee;
    setMarquee(null);
    if (!m) return;
    const hits = g.params.filter((p) => vis.has(p))
      .flatMap((p) => keysInValueRect(
        curves.get(p)?.keys ?? [], m.f0, m.f1, m.v0, m.v1));
    const refs = hits.map(keyRef);
    if (!refs.length) {
      if (!m.additive) onSelectKeys([], null);
      return;
    }
    onSelectKeys(m.additive ? [...selKeys, ...refs] : refs,
      refs[refs.length - 1]);
  };

  /* ── viewport ops ─────────────────────────────────────────────── */

  const zoomX = (factor: number, center?: number) => {
    const c = center ?? (view.f0 + view.f1) / 2;
    const ns = Math.min(20000, Math.max(4, span / factor));
    setView({
      f0: Math.min(c, c - (c - view.f0) * (ns / span)),
      f1: c + (view.f1 - c) * (ns / span),
    });
  };
  const zoomY = (g: UnitGroup, factor: number) => {
    const r = rangeOf(g);
    const c = (r.v0 + r.v1) / 2;
    const ns = Math.max(1e-3, (r.v1 - r.v0) / factor);
    setYAdj((m) => ({ ...m,
      [g.id]: { v0: c - ns / 2, v1: c + ns / 2 } }));
  };
  const panX = (dF: number) =>
    setView((v) => ({ f0: v.f0 + dF, f1: v.f1 + dF }));
  const panY = (g: UnitGroup, dV: number) => {
    const r = rangeOf(g);
    setYAdj((m) => ({ ...m,
      [g.id]: { v0: r.v0 + dV, v1: r.v1 + dV } }));
  };
  const fitAll = () => {
    setView({ f0: -2, f1: Math.max(24, Math.ceil(extent)) + 8 });
    setYAdj({});
  };
  const fitSelected = () => {
    const gks = selKeys.map(graphKeyOf)
      .filter((k): k is GraphKey => !!k && k.disp !== null);
    if (!gks.length) { onIssue("no selected keys to fit"); return; }
    const fA = Math.min(...gks.map((k) => k.disp!));
    const fB = Math.max(...gks.map((k) => k.disp!));
    const pad = Math.max(4, (fB - fA) * 0.2);
    setView({ f0: fA - pad, f1: fB + pad });
    // per-group y fit: keep within each group's data
    const next: Record<string, ValueRange> = {};
    for (const g of groups) {
      const vals = gks.filter((k) => g.params.includes(k.param))
        .map((k) => k.value);
      if (!vals.length) continue;
      const lo = Math.min(...vals), hi = Math.max(...vals);
      const p = Math.max(Math.abs(hi - lo) * 0.25, 1e-3);
      next[g.id] = { v0: lo - p, v1: hi + p };
    }
    setYAdj(next);
  };

  const onWheel = (e: React.WheelEvent, g?: UnitGroup) => {
    if (e.ctrlKey || e.metaKey) {
      const rect = (e.currentTarget as HTMLElement)
        .getBoundingClientRect();
      const c = view.f0 + (e.clientX - rect.left) / ppf;
      zoomX(e.deltaY < 0 ? 1.25 : 0.8, c);
    } else if (e.altKey && g) {
      zoomY(g, e.deltaY < 0 ? 1.25 : 0.8);
    } else if (e.shiftKey && g) {
      panY(g, e.deltaY * (rangeOf(g).v1 - rangeOf(g).v0) / 400);
    } else {
      panX((e.deltaX + e.deltaY) / ppf);
    }
  };

  /* ── ruler ────────────────────────────────────────────────────── */
  const interval = tickInterval(detail, ppf);
  const fTicks: number[] = [];
  for (let f = Math.ceil(view.f0 / interval) * interval;
       f <= view.f1; f += interval) fTicks.push(f);

  const scrub = (e: React.PointerEvent) => {
    const rect = (e.currentTarget as HTMLElement)
      .getBoundingClientRect();
    const f = Math.max(0, Math.min(Math.ceil(extent),
      Math.round(view.f0 + (e.clientX - rect.left) / ppf)));
    onPlayhead(clip.start_frames + f);
  };

  /* ── double-click insert ──────────────────────────────────────── */
  const insertAt = (e: React.MouseEvent, g: UnitGroup) => {
    if (busy) return;
    const rect = (e.currentTarget as HTMLElement)
      .getBoundingClientRect();
    const dispF = view.f0 + (e.clientX - rect.left) / ppf;
    const f = Math.max(0, Math.round(dispF));
    const r = rangeOf(g);
    const v = yToValue(e.clientY - rect.top, r, laneH);
    // target param: focused selection in this group, else first
    // visible param of the group — insertion is always explicit.
    const target = (focusKey && g.params.includes(focusKey.param)
      ? focusKey.param
      : g.params.find((p) => vis.has(p)))!;
    const ch = byParam.get(target);
    if (ch && !EDITABLE.has(ch.time_domain)) {
      onIssue(`${target} uses the reserved ${ch.time_domain} domain — ` +
        "its keys are read-only");
      return;
    }
    const stored = ch ? dispToChannelFrame(ch, f, clip, detail) : f;
    if (stored === null) {
      onIssue(`${target}: no editable coordinate at clip-local ${f}`);
      return;
    }
    if (!Number.isInteger(stored)) {
      onIssue(`${target}: clip-local ${f} maps to a fractional ` +
        "channel frame — insert on a render boundary");
      return;
    }
    const bad = valueBoundIssue(target, v);
    if (bad) { onIssue(bad); return; }
    if (ch?.keys.some((k) => k.frame === stored)) {
      onIssue(`${target} already has a key there — move it instead`);
      return;
    }
    onStage([opAnimSet(clip.id, { param: target, frame: f,
      frameDomain: "clip_local", value: v, interp: "linear" })],
      `add a ${target} keyframe at clip-local ${f}`);
  };

  /* ── keyboard on a key marker ─────────────────────────────────── */
  const onKeyKey = (e: React.KeyboardEvent, k: GraphKey, g: UnitGroup) => {
    if (busy) return;
    if (e.key === "Escape") {
      setGhost(null); setHGhost(null); return;
    }
    if (e.key === "Delete" || e.key === "Backspace") {
      const members = selKeys.length ? selKeys : [keyRef(k)];
      onStage(members.map((s) => opAnimDelete(clip.id, {
        channelId: s.channelId, keyId: s.keyId })),
        `delete ${members.length} keyframe${members.length === 1
          ? "" : "s"}`);
      return;
    }
    const r = rangeOf(g);
    const vStep = niceStep(r.v1 - r.v0, 10);
    const fStep = e.shiftKey ? 10 : 1;
    if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"]
        .includes(e.key)) {
      e.preventDefault();
      const members: GraphKey[] = [];
      const src = isSel(k) ? selKeys : [keyRef(k)];
      for (const s of src) {
        const gk = graphKeyOf(s);
        if (gk && gk.disp !== null) members.push(gk);
      }
      const dF = e.key === "ArrowLeft" ? -fStep
        : e.key === "ArrowRight" ? fStep : 0;
      const dV = e.key === "ArrowUp" ? vStep
        : e.key === "ArrowDown" ? -vStep : 0;
      setGhost({ members, dF, dV, groupId: g.id });
      return;
    }
    if (e.key === "Enter" && ghost) {
      e.preventDefault();
      finishGhost(ghost);
    }
  };

  /* ── render ───────────────────────────────────────────────────── */
  const selCount = selKeys.length;
  const empty = channels.length === 0;
  const ghostPts = ghost
    ? ghost.members
        .filter((m) => m.disp !== null)
        .map((m) => ({ keyId: m.keyId, param: m.param,
          f: m.disp! + ghost.dF, v: m.value + ghost.dV }))
    : [];

  return (
    <div className="mt-3" data-testid="anim-curve-graph">
      {/* ── header: channel browser + viewport controls ───────── */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h4 className="text-[11px] font-semibold text-fg">
          Curve graph
        </h4>
        <div className="flex flex-wrap items-center gap-1"
          role="group" aria-label="Channel visibility">
          {Object.keys(PARAMS).map((p) => {
            const ch = byParam.get(p);
            const hasBezier = !!ch?.keys.some((k) => k.interp === "bezier");
            return (
              <button key={p}
                onClick={() => toggleVis(p)}
                aria-pressed={vis.has(p)}
                aria-label={`${vis.has(p) ? "Hide" : "Show"} ${p}` +
                  (ch?.enabled === false ? " (channel disabled)" : "")}
                title={`${p} · ${unitOfParam(p) || "unitless"}` +
                  (ch ? ` · ${ch.keys.length} key(s)` +
                    (ch.enabled ? "" : " · disabled")
                    : " · no channel") +
                  (hasBezier
                    ? " · contains advanced bezier — export refuses " +
                      "committed advanced curves"
                    : "")}
                className={clsx(
                  "flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px]",
                  vis.has(p)
                    ? "border-line text-fg"
                    : "border-line/50 text-faint opacity-50",
                  ch && !ch.enabled && "line-through")}>
                <span className="inline-block h-2 w-2 rounded-full"
                  style={{ background: PARAM_COLORS[p] }} aria-hidden />
                {p}
                {hasBezier && (
                  <span className="rounded border border-amber/50 px-0.5 text-[8px] text-amber-300"
                    title="committed bezier keys — the current exporter refuses advanced curves until converted">
                    adv
                  </span>
                )}
              </button>
            );
          })}
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-1 text-[10px]">
          <button onClick={() => zoomX(1.5)} aria-label="Zoom in horizontally"
            className="rounded border border-line px-1.5 py-0.5 text-muted hover:text-fg">+f</button>
          <button onClick={() => zoomX(1 / 1.5)} aria-label="Zoom out horizontally"
            className="rounded border border-line px-1.5 py-0.5 text-muted hover:text-fg">−f</button>
          <button onClick={fitAll}
            className="rounded border border-line px-1.5 py-0.5 text-muted hover:text-fg">
            Fit all</button>
          <button onClick={fitSelected}
            className="rounded border border-line px-1.5 py-0.5 text-muted hover:text-fg">
            Fit keys</button>
          <label className="flex items-center gap-1 text-faint">
            <input type="checkbox" checked={frameSnap}
              onChange={(e) => setFrameSnap(e.target.checked)} />
            snap f
          </label>
          <label className="flex items-center gap-1 text-faint">
            <input type="checkbox" checked={valueSnap}
              onChange={(e) => setValueSnap(e.target.checked)} />
            snap v
          </label>
          <span className="text-[9px] text-faint"
            title="scroll: pan frames · ctrl+scroll: zoom frames · alt+scroll: zoom value · shift+scroll: pan value">
            ?</span>
        </div>
      </div>

      {empty ? (
        <p className="mt-2 rounded border border-dashed border-line p-3 text-[11px] text-muted"
          data-testid="graph-empty">
          No animation channels on this clip — add keys in the
          inspector or double-click a graph lane below (params toggle
          on demand).
        </p>
      ) : null}

      {/* ── shared clip-local ruler + scrub ─────────────────────── */}
      <div className="mt-1.5 flex items-stretch">
        <div className="w-14 shrink-0" aria-hidden />
        <div ref={bodyRef} className="relative h-5 flex-1 overflow-hidden rounded-t border border-line bg-panel/60 select-none"
          data-testid="graph-ruler"
          role="slider" aria-label="Playhead (clip-local frames)"
          aria-valuemin={0} aria-valuemax={Math.ceil(extent)}
          aria-valuenow={clipLocal}
          tabIndex={0}
          onPointerDown={scrub}
          onWheel={(e) => onWheel(e)}
          onKeyDown={(e) => {
            if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
              onPlayhead(clip.start_frames + Math.max(0,
                Math.min(Math.ceil(extent),
                  clipLocal + (e.key === "ArrowRight" ? 1 : -1))));
            }
          }}>
          {fTicks.map((f) => (
            <div key={f}
              className="absolute top-0 bottom-0 border-l border-line/60 pl-0.5 text-[8px] text-faint"
              style={{ left: X(f) }}>
              {f}f
              <span className="ml-1 text-faint/60">{fmtTc(f, detail)}</span>
            </div>
          ))}
          <div className="absolute top-0 bottom-0 w-px bg-teal"
            style={{ left: X(clipLocal) }} aria-hidden />
        </div>
      </div>

      {/* ── unit-family lanes ───────────────────────────────────── */}
      {groups.length === 0 && !empty && (
        <p className="rounded border border-dashed border-line p-3 text-[11px] text-muted"
          data-testid="graph-allhidden">
          All channels hidden — toggle a parameter above.
        </p>
      )}
      {groups.map((g) => {
        const gCurves = g.params.filter((p) => vis.has(p))
          .map((p) => curves.get(p))
          .filter((c): c is ChannelCurve => !!c);
        const missing = g.params.filter((p) => vis.has(p)
          && !byParam.has(p));
        const r = rangeOf(g);
        const ticks = valueTicks(r, 5);
        const Y = (v: number) => valueToY(v, r, laneH);
        return (
          <div key={g.id} className="flex items-stretch border-x border-b border-line"
            data-testid={`graph-group-${g.id}`}>
            {/* value axis */}
            <div className="relative w-14 shrink-0 border-r border-line bg-panel/60"
              aria-hidden={false}>
              <span className="absolute left-1 top-1 text-[9px] text-faint">
                {g.label} <span className="text-faint/70">({g.unit})</span>
              </span>
              {ticks.map((v) => (
                <span key={v}
                  className="absolute right-1 -translate-y-1/2 text-[8px] text-faint"
                  style={{ top: Y(v) }}>
                  {g.id === "norm" && g.params.includes("opacity")
                    ? fmtValue("opacity", v) + "%"
                    : fmtValue(g.params[0], v)}
                </span>
              ))}
            </div>
            {/* graph area */}
            <div className="relative flex-1 overflow-hidden"
              style={{ height: laneH }}
              data-testid={`graph-lane-${g.id}`}
              onPointerDown={(e) => {
                if (e.target === e.currentTarget
                    || (e.target as HTMLElement).tagName === "path"
                    || (e.target as HTMLElement).tagName === "svg") {
                  beginMarquee(e, g);
                }
              }}
              onPointerMove={(e) => {
                onKeyMove(e, g); onHandleMove(e, g);
                onMarqueeMove(e, g);
              }}
              onPointerUp={() => {
                endKeyDrag(); endHandleDrag(); endMarquee(g);
              }}
              onDoubleClick={(e) => {
                if (e.target === e.currentTarget
                    || (e.target as HTMLElement).tagName === "svg"
                    || (e.target as HTMLElement).tagName === "path") {
                  insertAt(e, g);
                }
              }}
              onWheel={(e) => onWheel(e, g)}>
              <svg className="absolute inset-0 h-full w-full"
                aria-hidden="true">
                {/* vertical frame grid */}
                {fTicks.map((f) => (
                  <line key={f} x1={X(f)} x2={X(f)} y1={0} y2={laneH}
                    stroke="currentColor" className="text-line/50"
                    strokeDasharray="2 4" />
                ))}
                {/* horizontal value grid */}
                {ticks.map((v) => (
                  <line key={v} x1={0} x2={graphW} y1={Y(v)} y2={Y(v)}
                    stroke="currentColor" className="text-line/50"
                    strokeDasharray={v === 0 ? undefined : "2 4"} />
                ))}
                {/* curves — one path per channel; hold steps are real
                    discontinuities (separate sub-paths, drawn as step
                    edges, never smoothed) */}
                {gCurves.map((c) => (
                  <path key={c.channelId}
                    data-testid={`graph-curve-${c.param}`}
                    d={c.paths.map((line) =>
                      line.map((p, i) =>
                        `${i === 0 ? "M" : "L"}${X(p.f).toFixed(2)},` +
                        `${Y(p.v).toFixed(2)}`).join("")).join(" ")}
                    fill="none"
                    stroke={PARAM_COLORS[c.param]}
                    strokeWidth={1.5}
                    strokeDasharray={c.enabled ? undefined : "5 3"}
                    opacity={c.enabled ? 0.95 : 0.45}
                  />
                ))}
                {/* static lines for visible params without a channel */}
                {missing.map((p) => {
                  const v = evaluatedValue(p)
                    ?? PARAMS[p]?.default ?? 0;
                  return (
                    <line key={p} x1={0} x2={graphW}
                      y1={Y(v)} y2={Y(v)}
                      stroke={PARAM_COLORS[p]} strokeWidth={1}
                      strokeDasharray="4 4" opacity={0.4}
                      data-testid={`graph-static-${p}`} />
                  );
                })}
                {/* playhead */}
                <line x1={X(clipLocal)} x2={X(clipLocal)}
                  y1={0} y2={laneH} stroke="#4cd7c6" strokeWidth={1} />
                {/* tangent handles: key→tip segments for selected
                    keys on bezier segments */}
                {gCurves.flatMap((c) => {
                  const ch = byId.get(c.channelId);
                  if (!ch) return [];
                  const cks: Keyframe[] = ch.keys.map((k) => ({
                    frame: k.frame, value: k.value,
                    interp: k.interp as Keyframe["interp"],
                    curve: (k.curve ?? undefined) as Keyframe["curve"],
                  }));
                  return c.keys.flatMap((k) => {
                    if (!isSel(k) || k.disp === null) return [];
                    const idx = cks.findIndex(
                      (kk) => kk.frame === k.stored);
                    return (["in", "out"] as const).flatMap((side) => {
                      const h = idx >= 0
                        ? handleInfo(cks, idx, side) : null;
                      if (!h) return [];
                      const chF = dispToChannelFrame(ch, k.disp!, clip, detail);
                      if (chF === null) return [];
                      const ghostTip = hGhost && hGhost.keyId === k.keyId
                        && hGhost.side === side ? hGhost : null;
                      const tF = ghostTip ? ghostTip.tipF : h.tipF;
                      const tV = ghostTip ? ghostTip.tipV : h.tipV;
                      const tDisp = keyDisplayOf(ch, tF, clip, detail);
                      if (tDisp === null) return [];
                      return [
                        <g key={`${k.keyId}-${side}`}>
                          <line x1={X(k.disp!)} y1={Y(k.value)}
                            x2={X(tDisp)} y2={Y(tV)}
                            stroke={PARAM_COLORS[c.param]}
                            strokeWidth={1}
                            strokeDasharray={h.authored ? undefined
                              : "3 3"}
                            opacity={0.8}
                            data-testid={
                              `handle-line-${k.keyId}-${side}`} />
                        </g>,
                      ];
                    });
                  });
                })}
                {/* marquee rect */}
                {marquee && marquee.groupId === g.id && (
                  <rect
                    x={Math.min(X(marquee.f0), X(marquee.f1))}
                    y={Math.min(Y(marquee.v0), Y(marquee.v1))}
                    width={Math.abs(X(marquee.f1) - X(marquee.f0))}
                    height={Math.abs(Y(marquee.v1) - Y(marquee.v0))}
                    fill="rgba(76,215,198,0.08)"
                    stroke="#4cd7c6" strokeDasharray="3 3"
                    data-testid="graph-marquee" />
                )}
              </svg>
              {/* key markers — real buttons for focus/keyboard */}
              {gCurves.flatMap((c) => c.keys.map((k) => {
                if (k.disp === null || !k.inClip) return null;
                const ghostPt = ghost?.members.find(
                  (m) => m.keyId === k.keyId);
                const gD = ghostPt && ghost?.groupId === g.id
                  ? ghost.dV : 0;
                const fD = ghostPt ? (ghost?.dF ?? 0) : 0;
                const x = X(k.disp + fD);
                const y = Y(k.value + gD);
                const gl = interpGlyph(k.interp);
                const sel = isSel(k);
                const pending = pendingKeys.has(k.keyId);
                return (
                  <button key={k.keyId}
                    data-testid={`gkey-${k.keyId}`}
                    onPointerDown={(e) => beginKeyDrag(e, k, g)}
                    onPointerMove={(e) => onKeyMove(e, g)}
                    onPointerUp={endKeyDrag}
                    onKeyDown={(e) => onKeyKey(e, k, g)}
                    aria-pressed={sel}
                    aria-label={`${k.keyId} ${gl.label} key on ${k.param} ` +
                      `at ${k.coord ?? "—"} (${fmtValue(k.param, k.value)}` +
                      ` ${unitOfParam(k.param)})` +
                      (pending ? " — pending proposal" : "")}
                    title={`${k.param} ${gl.label}`}
                    className={clsx(
                      "absolute -translate-x-1/2 -translate-y-1/2 h-2.5 w-2.5 border outline-none",
                      k.interp === "linear" && "rotate-45",
                      (k.interp === "ease_in_out" || k.interp === "bezier")
                        && "rounded-full",
                      k.interp === "bezier" && "h-3 w-3",
                      sel
                        ? "border-white ring-1 ring-teal"
                        : "border-line",
                      pending && "ring-1 ring-amber-400",
                      "focus-visible:ring-2 focus-visible:ring-teal")}
                    style={{ left: x, top: y,
                      background: PARAM_COLORS[k.param],
                      opacity: c.enabled ? 1 : 0.5 }} />
                );
              }))}
              {/* ghost marker at each moving member */}
              {ghostPts.filter((m) =>
                groupOfParam(m.param)?.id === g.id).map((m) => (
                  <div key={`ghost-${m.keyId}`}
                    className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 h-2.5 w-2.5 rounded-full border border-dashed border-teal"
                    style={{ left: X(m.f), top: Y(m.v) }}
                    aria-hidden data-testid={`ghost-${m.keyId}`} />
                ))}
              {/* handle tips — buttons for keyboard focus + drag */}
              {gCurves.flatMap((c) => {
                const ch = byId.get(c.channelId);
                if (!ch) return [];
                const cks: Keyframe[] = ch.keys.map((k) => ({
                  frame: k.frame, value: k.value,
                  interp: k.interp as Keyframe["interp"],
                  curve: (k.curve ?? undefined) as Keyframe["curve"],
                }));
                return c.keys.flatMap((k) => {
                  if (!isSel(k) || k.disp === null) return [];
                  const idx = cks.findIndex(
                    (kk) => kk.frame === k.stored);
                  return (["in", "out"] as const).flatMap((side) => {
                    const h = idx >= 0
                      ? handleInfo(cks, idx, side) : null;
                    if (!h) return [];
                    const ghostTip = hGhost && hGhost.keyId === k.keyId
                      && hGhost.side === side ? hGhost : null;
                    const tF = ghostTip ? ghostTip.tipF : h.tipF;
                    const tV = ghostTip ? ghostTip.tipV : h.tipV;
                    const tDisp = keyDisplayOf(ch, tF, clip, detail);
                    if (tDisp === null) return [];
                    return [
                      <button key={`${k.keyId}-${side}-tip`}
                        data-testid={`handle-${k.keyId}-${side}`}
                        onPointerDown={(e) =>
                          beginHandleDrag(e, k, side, h.mode)}
                        onPointerUp={endHandleDrag}
                        onKeyDown={(e) => {
                          if (e.key === "Escape") setHGhost(null);
                        }}
                        aria-label={`${side}-tangent handle on ${k.keyId} ` +
                          `(${h.mode}${h.authored
                            ? ` s=${h.s.toFixed(3)} w=${h.w.toFixed(3)}`
                            : " resolved"})`}
                        className={clsx(
                          "absolute -translate-x-1/2 -translate-y-1/2 h-2 w-2 rounded-full border outline-none",
                          h.authored
                            ? "border-white"
                            : "border-dashed border-line",
                          "focus-visible:ring-2 focus-visible:ring-teal")}
                        style={{ left: X(tDisp), top: Y(tV),
                          background: PARAM_COLORS[k.param] }} />,
                    ];
                  });
                });
              })}
            </div>
          </div>
        );
      })}
      {/* outside-extent / unmappable keys stay visible */}
      {(() => {
        const outside = [...curves.values()].flatMap((c) =>
          c.keys.filter((k) => k.disp === null || !k.inClip));
        if (!outside.length) return null;
        return (
          <div className="flex flex-wrap items-center gap-1 border-x border-b border-line px-2 py-1 text-[10px] text-muted"
            data-testid="graph-outside-keys">
            <span className="text-faint">
              outside clip extent — retained:
            </span>
            {outside.map((k) => (
              <button key={k.keyId}
                onClick={() => onSelectKeys([keyRef(k)], keyRef(k))}
                aria-label={`retained key ${k.keyId} on ${k.param}`}
                className="rounded border border-line px-1 py-0.5 hover:text-teal">
                ◈ {k.keyId}
              </button>
            ))}
          </div>
        );
      })()}
      {/* resize handle + status row */}
      <div className="flex items-center gap-3 border-x border-b border-line px-2 py-1 text-[9px] text-faint">
        <button
          aria-label="Resize graph lanes (drag vertically)"
          className="cursor-row-resize select-none rounded border border-line px-2 text-muted"
          data-testid="graph-resize"
          onPointerDown={(e) => {
            dragRef.current = { kind: "resize",
              startX: e.clientX, startY: e.clientY };
            (e.target as HTMLElement)
              .setPointerCapture?.(e.pointerId);
          }}
          onPointerMove={(e) => {
            if (dragRef.current?.kind !== "resize") return;
            setLaneH((h) => Math.min(320, Math.max(90,
              h + (e.movementY || 0))));
          }}
          onPointerUp={() => { dragRef.current = null; }}>
          ↕
        </button>
        <span data-testid="graph-status">
          {ghost
            ? `moving ${ghost.members.length} key(s) ` +
              `Δ${ghost.dF}f` +
              (ghost.dV !== 0 ? ` Δ${ghost.dV.toFixed(3)}` : "") +
              " — release to preview"
            : hGhost
              ? `${hGhost.side}-tangent ${hGhost.keyId}` +
                (hGhost.transition ? ` (${hGhost.transition})` : "")
              : marquee
                ? "marquee selecting…"
                : `${selCount} key(s) selected` +
                  (focusKey ? ` · focus ${focusKey.keyId}` : "")}
        </span>
        <span className="ml-auto">
          clip-local {Math.max(0, Math.round(view.f0))}–
          {Math.round(view.f1)}f ·{" "}
          {fmtTc(Math.max(0, clipLocal), detail)}
        </span>
      </div>
    </div>
  );
}

const EDITABLE = new Set(["clip_local", "source_content"]);

/** display-position helper mirroring keyDisplayFrame (fractional). */
function keyDisplayOf(
  ch: { time_domain: string; origin_tl_frames: number },
  chanFrame: number, clip: TimelineClip,
  tl: Pick<TimelineDetail, "fps_num" | "fps_den">,
): number | null {
  if (ch.time_domain === "clip_local") {
    return chanFrame + ch.origin_tl_frames;
  }
  if (ch.time_domain === "source_content") {
    return (chanFrame - clip.in_frame)
      * clip.src_fps_den * tl.fps_num
      / (clip.src_fps_num * tl.fps_den);
  }
  return null;
}
