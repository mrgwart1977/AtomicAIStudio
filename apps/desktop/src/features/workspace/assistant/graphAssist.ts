/** AVEP-2-I2-QM (R03) — substantive graph-context integration for the
 * local deterministic assistant.
 *
 * The Animation workspace publishes the curve-graph selection
 * (`editGraphSel`). This module resolves that selection against the
 * authoritative clip state, plans the bounded supported governed
 * operations that apply to the ACTUAL canonical key identity
 * (channel/key/param/interp/tangent modes/domain/pending state), and
 * parses the bounded graph-instruction grammar. Resolved ops are
 * pinned at interpret time — a later selection change cannot
 * silently redirect a staged proposal; divergence is disclosed.
 * Everything plans through the same preview→approval→commit bridge —
 * nothing here executes. */

import type {
  AnimChannelRow, AnimKeyframe, TimelineClip, TimelineDetail,
} from "../../../api/types";
import {
  keyDisplayFrame, opAnimCurve, opAnimDelete, opAnimInterp,
  opAnimSet, type AnimOp,
} from "../anim/animBridge";
import { INTERP_MODES, PARAMS } from "../anim/animEval";

export interface GraphSelRef {
  timelineId: string; clipId: string;
  channelId: string; keyId: string; param: string;
  count: number;
}

export interface GraphCtx {
  sel: GraphSelRef;
  channel: AnimChannelRow;
  key: AnimKeyframe;
  prev: AnimKeyframe | null;
  next: AnimKeyframe | null;
  /** display (clip-local) frame of the focused key. */
  frame: number;
  /** true when the key is covered by the shared pending proposal —
   * committed state is reported, never the staged projection. */
  pending: boolean;
  /** bezier-bearing sides: in-segment exists iff prev.interp ===
   * "bezier"; out-segment iff key.interp === "bezier". */
  inSeg: boolean;
  outSeg: boolean;
  unified: boolean;
  authoredCurve: boolean;
}

/** Resolve the published graph selection against authoritative clip
 * state. Returns null when the selection is stale (no matching
 * channel/key) — callers disclose instead of acting on it. */
export function graphContext(
  clip: TimelineClip,
  detail: Pick<TimelineDetail, "fps_num" | "fps_den">,
  sel: GraphSelRef | null,
  pendingOps: readonly Record<string, unknown>[],
): GraphCtx | null {
  if (!sel || sel.clipId !== clip.id) return null;
  const ch = clip.animation?.channels.find(
    (c) => c.id === sel.channelId) ?? null;
  const key = ch?.keys.find((k) => k.id === sel.keyId) ?? null;
  if (!ch || !key) return null;
  const i = ch.keys.indexOf(key);
  const prev = i > 0 ? ch.keys[i - 1] : null;
  const next = i < ch.keys.length - 1 ? ch.keys[i + 1] : null;
  const mode = (side: "in" | "out") => {
    const c = key.curve as Record<string, unknown> | undefined;
    return String((c?.[side] as Record<string, unknown> | undefined)
      ?.mode ?? "auto");
  };
  const pending = pendingOps.some(
    (o) => o.key_id === key.id);
  const curve = key.curve as
    { in?: unknown; out?: unknown } | undefined;
  return {
    sel, channel: ch, key, prev, next,
    frame: keyDisplayFrame(ch, key.frame, clip, detail) ?? NaN,
    pending,
    inSeg: !!prev && prev.interp === "bezier",
    outSeg: !!next && key.interp === "bezier",
    unified: mode("in") === "unified" && mode("out") === "unified",
    authoredCurve: !!curve && (curve.in !== undefined
      || curve.out !== undefined),
  };
}

export interface GraphAction {
  id: string;
  label: string;
  /** why this applies to the focused key — selection-dependent. */
  why: string;
  ops: AnimOp[];
}

/** Supported tangent-mode names for the graph instruction grammar. */
const TANGENT_WORDS: Array<[RegExp, string]> = [
  [/\bunif(?:y|ied)\b|\blink(?:ed)?\b/i, "unified"],
  [/\bbreak\b|\bbroken\b|\bindependent\b|\bseparate\b/i, "manual"],
  [/\bauto(?:matic)?\b|\bsmooth(?:ly|ed)?\b|\bdefault\b/i, "auto"],
  [/\bflat\b|\blevel\b/i, "flat"],
  [/\blinear\b/i, "linear"],
];

/** The bounded governed actions applicable to the resolved context —
 * per-key ops cover the WHOLE selection (canonical identities pinned
 * verbatim); the focused key drives applicability. */
export function planGraphActions(
  ctx: GraphCtx,
  all: readonly { channelId: string; keyId: string }[],
): GraphAction[] {
  const { clipId } = ctx.sel;
  const perKey = (mk: (keyId: string) => AnimOp) =>
    all.map((k) => mk(k.keyId));
  const out: GraphAction[] = [];

  if (ctx.inSeg || ctx.outSeg) {
    out.push({
      id: "smooth", label: "Smooth tangents",
      why: (ctx.inSeg && ctx.outSeg)
        ? "automatic tangents on both bezier sides"
        : `automatic tangent on the ` +
          `${ctx.inSeg ? "incoming" : "outgoing"} bezier side`,
      ops: perKey((keyId) => opAnimCurve(clipId, {
        keyId, in: { mode: "auto" }, out: { mode: "auto" } })),
    });
  }
  if (ctx.outSeg) {
    for (const [name, label] of [
      ["ease_out", "Ease out of key"],
      ["ease_in_out", "Smooth ease through key"],
      ["anticipation", "Anticipation easing"],
      ["overshoot", "Overshoot easing"],
    ] as const) {
      out.push({
        id: `easing:${name}`, label,
        why: `named ${name} easing on the outgoing bezier segment`,
        ops: perKey((keyId) => opAnimCurve(clipId, {
          keyId, easing: name })),
      });
    }
  }
  if (ctx.inSeg) {
    out.push({
      id: "easing:ease_in", label: "Ease into key",
      why: "named ease_in on the incoming bezier segment " +
        "(staged on the previous key's out side)",
      ops: ctx.prev
        ? [opAnimCurve(clipId, {
            keyId: ctx.prev.id, easing: "ease_in" })]
        : [],
    });
  }
  for (const m of INTERP_MODES) {
    if (m === ctx.key.interp) continue;
    out.push({
      id: `interp:${m}`,
      label: `Make ${m.replace(/_/g, " ")}`,
      why: `outgoing interpolation ${ctx.key.interp} → ${m}` +
        (all.length > 1 ? ` on ${all.length} selected keys` : ""),
      ops: perKey((keyId) => opAnimInterp(clipId, {
        keyId, interp: m })),
    });
  }
  if (ctx.unified) {
    out.push({
      id: "link:false", label: "Break tangents",
      why: "independent in/out tangent editing",
      ops: perKey((keyId) => opAnimCurve(clipId, {
        keyId, link: false })),
    });
  } else if (ctx.inSeg && ctx.outSeg) {
    out.push({
      id: "link:true", label: "Unify tangents",
      why: "one slope drives both tangent sides",
      ops: perKey((keyId) => opAnimCurve(clipId, {
        keyId, link: true })),
    });
  }
  if (ctx.authoredCurve) {
    out.push({
      id: "reset", label: "Reset tangents",
      why: "restore resolved automatic tangents",
      ops: perKey((keyId) => opAnimCurve(clipId, {
        keyId, reset: true })),
    });
  }
  if (ctx.key.interp === "bezier") {
    out.push({
      id: "convert", label: "Convert for export",
      why: "advanced bezier → qualified ease_in_out so exported " +
        "surfaces stay supported",
      ops: perKey((keyId) => opAnimInterp(clipId, {
        keyId, interp: "ease_in_out" })),
    });
  }
  out.push({
    id: "delete",
    label: all.length > 1
      ? `Delete ${all.length} keys` : "Delete this key",
    why: "destructive — staged, never applied without approval",
    ops: perKey((keyId) => opAnimDelete(clipId, { keyId })),
  });
  return out;
}

/** Supported interpolation value edits: "set the key to 5px" /
 * "value 0.8" — value-only anim.set on the stored identity. */
export function graphValueAction(
  ctx: GraphCtx, value: number,
): GraphAction {
  const spec = PARAMS[ctx.sel.param];
  const issues: string[] = [];
  if (spec?.minimum !== null && spec?.minimum !== undefined &&
      value < spec.minimum) {
    issues.push(`${ctx.sel.param} minimum is ${spec.minimum}` +
      ` — ${value} is below it`);
  }
  if (spec?.maximum !== null && spec?.maximum !== undefined &&
      value > spec.maximum) {
    issues.push(`${ctx.sel.param} maximum is ${spec.maximum}` +
      ` — ${value} is above it`);
  }
  return {
    id: "set-value",
    label: `Set ${ctx.sel.param} to ${value}`,
    why: issues[0] ??
      `value-only edit on key ${ctx.key.id} at frame ${ctx.frame}`,
    ops: issues.length ? [] : [opAnimSet(ctx.sel.clipId, {
      channelId: ctx.channel.id, keyId: ctx.key.id, value })],
  };
}

export interface ParsedGraphIntent {
  /** resolved action id from planGraphActions, or "set-value". */
  actionId: string | null;
  understood: string[];
  issues: string[];
  /** for set-value — the requested value. */
  value?: number;
}

/** Whether a prompt addresses the graph selection (trigger words).
 * Recipe prompts are unaffected — routing happens before the recipe
 * grammar, and only on an explicit graph reference. */
export const GRAPH_TRIGGER =
  /\b(selected|selection|graph|key|keys|keyframe|keyframes|tangent|tangents|handle|handles|curve|curves|bezier|hold)\b/i;

/** Parse the bounded graph-instruction grammar. `ctx` may be null —
 * availability issues are reported against the real selection state,
 * never silently redirected. */
export function parseGraphIntent(
  text: string, ctx: GraphCtx | null,
): ParsedGraphIntent {
  const understood: string[] = [];
  const issues: string[] = [];
  let actionId: string | null = null;
  let value: number | undefined;

  const claim = (id: string, what: string) => {
    if (actionId && actionId !== id) {
      issues.push("several different graph actions in one prompt — " +
        "say one at a time");
      return;
    }
    if (!actionId) understood.push(what);
    actionId = actionId ?? id;
  };

  const val = text.match(
    /(?:to|value|at)\s+(-?\d+(?:\.\d+)?)\s*(px|%|deg(?:rees?)?)?/i);
  const interpM = text.match(
    /\b(linear|hold|stepped?|bezier|ease[-_ ]?in[-_ ]?out|eased?|smooth)\b/i);
  const easingM = text.match(
    /\b(ease[-_ ]?in(?:to)?(?!([-_ ]?out))|ease[-_ ]?out|anticipation|overshoot)\b/i);
  const smoothM = text.match(/\bsmooth(?:ly|ed|en)?\b|\bauto(?:matic)?\b/i);
  const tanM = TANGENT_WORDS.find(([re]) => re.test(text));
  const resetM = text.match(/\breset(?:ting)?\s*(?:the\s+)?tangents?\b|\breset\b/i);
  const convertM = text.match(/\bconvert(?:ing)?\b|\bexport\b/i);
  const deleteM = text.match(/\bdelete\b|\bremove\b/i);
  const unifyM = text.match(/\bunif(?:y|ied)\b|\blink\b/i);
  const breakM = text.match(/\bbreak\b|\bindependent\b|\bseparate\b/i);

  if (deleteM) {
    claim("delete", "delete the selected key(s)");
  } else if (convertM) {
    claim("convert", "convert advanced interpolation for export");
  } else if (resetM) {
    claim("reset", "reset the key's tangents to automatic");
  } else if (breakM) {
    // Break BEFORE unify — "break the tangent link" contains "link"
    // and must not resolve to link:true.
    claim("link:false", "break the tangent link (independent sides)");
  } else if (unifyM) {
    claim("link:true", "unify the in/out tangents");
  } else if (easingM) {
    const name = easingM[1].toLowerCase().replace(/[-_ ]/g, "_");
    const id = name.startsWith("ease_in") && name !== "ease_in_out"
      ? "easing:ease_in" : `easing:${name}`;
    claim(id, `${name} easing on the selected key`);
  } else if (interpM && !smoothM && !val) {
    const w = interpM[1].toLowerCase()
      .replace(/[-_ ]/g, "");
    const it = w === "linear" ? "linear"
      : w === "hold" || w === "step" || w === "stepped" ? "hold"
      : w === "bezier" ? "bezier" : "ease_in_out";
    claim(`interp:${it}`, `interpolation ${it}`);
  } else if (smoothM || (tanM && /tangent|handle/i.test(text))) {
    if (tanM?.[1] === "unified") {
      claim("link:true", "unify the in/out tangents");
    } else if (tanM?.[1] === "manual") {
      claim("link:false", "independent tangent sides");
    } else {
      claim("smooth", "automatic (smooth) tangents");
    }
  } else if (val) {
    value = Number(val[1]);
    claim("set-value", `value ${value}`);
  }

  // Value magnitude alone (no action words) → set-value.
  if (!actionId && val) {
    value = Number(val[1]);
    actionId = "set-value";
    understood.push(`value ${value}`);
  }

  if (!actionId) {
    issues.push("no supported graph instruction found — say e.g. " +
      "'ease out of the selected key', 'make it linear', 'smooth " +
      "tangents', 'unify tangents', 'reset tangents', 'convert for " +
      "export', 'set the key to 5', or 'delete the key'");
  }
  if (actionId && !ctx) {
    issues.push("no graph keyframe is selected — pick a key in the " +
      "curve graph first (the instruction cannot be applied to an " +
      "empty selection)");
  } else if (actionId && ctx && actionId.startsWith("easing:")
      && !ctx.outSeg && actionId !== "easing:ease_in" && !ctx.inSeg) {
    issues.push(`key ${ctx.key.id} has no bezier segment — easings ` +
      "apply to bezier sides only; use 'smooth tangents' or change " +
      "interpolation first");
  } else if (actionId === "easing:ease_in" && ctx && !ctx.inSeg) {
    issues.push(`key ${ctx.key.id} has no incoming bezier segment`);
  } else if (actionId === "set-value" && ctx) {
    const act = graphValueAction(ctx, value!);
    if (act.ops.length === 0) issues.push(act.why);
  }

  // Meaningful leftovers — reported, never silently ignored.
  const masked = text
    .replace(/\b(?:selected|selection|graph|key|keys|keyframe|keyframes|tangent|tangents|handle|handles|curve|curves|the|this|it|of|on|a|an|to|at|its|please|make|use|for|me|my|into|onto|both|sides|side|in|out|value)\b/gi, " ")
    .replace(/-?\d+(\.\d+)?\s*(px|%|deg(ree)?s?)?/g, " ")
    .replace(/linear|hold|step|stepped|bezier|ease|eased|eases|in_out|smooth|smoothly|auto|automatic|flat|level|unify|unified|link|linked|break|broken|independent|separate|reset|resetting|convert|export|delete|remove|anticipation|overshoot|incoming|outgoing|interpolation|interp/gi, " ");
  const left = masked.match(/[a-z]{4,}/gi)
    ?.filter((w) => w.toLowerCase() !== "with" && w.toLowerCase() !== "from") ?? [];
  if (left.length) {
    issues.push(`didn't understand: ${left.join(", ")} — supported: ` +
      "interp modes, named easings, smooth/unify/break/reset " +
      "tangents, set value, convert for export, delete");
  }
  return { actionId, understood, issues };
}
