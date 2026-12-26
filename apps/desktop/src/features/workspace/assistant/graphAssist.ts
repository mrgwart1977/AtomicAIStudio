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
  opAnimSet, opAnimTransform, type AnimOp,
  type TransformFamily,
} from "../anim/animBridge";
import {
  duplicateOp, groupTargets, type AnimClipboardData,
} from "../anim/animOps";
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
  /** AVEP-2-I3 — an advanced-operation request resolved by
   * transformGraphAction (scale/reverse/stagger/distribute/ripple/
   * paste/duplicate) instead of a per-key action. */
  transform?: TransformSpec;
}

export interface TransformSpec {
  family: TransformFamily;
  factor?: number;
  interval?: number;
  delta?: number;
  /** duplicate — frames after the first selected key. */
  offset?: number;
}

/** Whether a prompt addresses the graph selection (trigger words).
 * Recipe prompts are unaffected — routing happens before the recipe
 * grammar, and only on an explicit graph reference. */
export const GRAPH_TRIGGER =
  /\b(selected|selection|graph|key|keys|keyframe|keyframes|tangent|tangents|handle|handles|curve|curves|bezier|hold|reverse|reversed|stagger|staggered|distribut\w+|ripple|rippled|paste|duplicat\w+|twice|faster|slower)\b/i;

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

  // AVEP-2-I3 — advanced-operation intents (§7H bounded grammar).
  // These run BEFORE the per-key chain: "reverse"/"stagger"/etc. name
  // whole-selection families, never a single-key action.
  const num = (s: string | undefined): number | undefined => {
    if (s === undefined) return undefined;
    const w = s.toLowerCase();
    if (/^-?\d+(?:\.\d+)?$/.test(w)) return Number(w);
    return WORD_NUM[w];
  };
  const reverseM = text.match(/\breverse(?:d)?\b/i);
  const WNUM = "one|two|three|four|five|six|seven|eight|nine|ten" +
    "|eleven|twelve";
  const staggerM = text.match(
    new RegExp(`\\bstagger(?:ed|ing)?\\b[^0-9]{0,40}?` +
      `\\b(-?\\d+|${WNUM})\\b`, "i"));
  const staggerV = staggerM !== null ||
    /\bstagger(?:ed|ing)?\b/i.test(text);
  const distributeM = text.match(
    /\bdistribut(?:e|ed|ing)\b|\bspace\s+(?:them|keys?|keyframes|these|those)\s*evenly\b|\bevenly\b/i);
  const rippleM = text.match(
    new RegExp(`\\bripple(?:d|ing)?\\b[^0-9]{0,40}?` +
      `\\b(-?\\d+|${WNUM})\\b`, "i"));
  const rippleV = rippleM !== null ||
    /\bripple(?:d|ing)?\b/i.test(text);
  const speedM = text.match(
    /\b(twice|half|\d+(?:\.\d+)?)\s*(?:x|×|times)?\s+(?:as\s+)?(fast(?:er)?|slow(?:er)?)\b/i);
  const speedBare = text.match(
    /\b(faster|slower|speed\s*up|slow(?:er|ing)?(?:\s*down)?|quicker)\b/i);
  const pasteM = text.match(/\bpaste\b/i);
  const dupeM = text.match(
    new RegExp(`\\bduplicat(?:e|ing)\\b[^0-9]{0,40}?` +
      `\\b(-?\\d+|${WNUM})\\b`, "i"));
  const dupeV = dupeM !== null ||
    /\bduplicat(?:e|ing)\b/i.test(text);

  const transforms: TransformSpec[] = [];
  if (reverseM) {
    transforms.push({ family: "reverse" });
    understood.push("reverse the selected keys");
  }
  if (staggerV) {
    const n = num(staggerM?.[1]);
    if (n === undefined) {
      issues.push("stagger needs an interval — e.g. 'stagger these " +
        "channels by 4 frames'");
    } else {
      transforms.push({ family: "stagger", interval: n });
      understood.push(`stagger channel groups by ${n} frame(s)`);
    }
  }
  if (distributeM) {
    transforms.push({ family: "distribute" });
    understood.push("distribute the selected keys evenly");
  }
  if (rippleV) {
    const n = num(rippleM?.[1]);
    if (n === undefined) {
      issues.push("ripple needs a frame delta — e.g. 'ripple " +
        "subsequent keys by 8 frames'");
    } else {
      transforms.push({ family: "ripple", delta: n });
      understood.push(`ripple by ${n} frame(s)`);
    }
  }
  if (speedM) {
    const mult = speedM[1].toLowerCase() === "twice" ? 2
      : speedM[1].toLowerCase() === "half" ? 0.5
      : Number(speedM[1]);
    const faster = /fast/i.test(speedM[2]);
    // "twice as fast"/"2x faster" → compress by 1/mult;
    // "twice as slow"/"2x slower" → stretch by mult;
    // "half as fast" → stretch by 2; "half as slow" → compress by 0.5.
    const factor = faster ? 1 / mult : mult;
    transforms.push({ family: "scale", factor });
    understood.push(`temporal scale ×${factor} ` +
      `(${speedM[1]} ${faster ? "faster" : "slower"})`);
  } else if (speedBare && !staggerV && !rippleV) {
    const w = speedBare[1].toLowerCase();
    const faster = /fast|speed|quick/.test(w);
    transforms.push({ family: "scale", factor: faster ? 0.5 : 2 });
    understood.push(`temporal scale ×${faster ? 0.5 : 2} ` +
      `(${faster ? "twice as fast" : "half as fast"})`);
  }
  if (pasteM) transforms.push({ family: "paste" });
  if (dupeV) {
    transforms.push({ family: "paste",
      offset: num(dupeM?.[1]) });
    understood.push("duplicate the selected keys" +
      (num(dupeM?.[1]) !== undefined
        ? ` by ${num(dupeM?.[1])} frame(s)` : ""));
  }
  const otherIntent = !!(deleteM || convertM || resetM || breakM ||
    unifyM || easingM || interpM || smoothM || val);
  if (transforms.length > 1
      || (transforms.length === 1 && otherIntent)) {
    issues.push("several different operations in one prompt — say " +
      "one at a time");
    return { actionId: null, understood, issues };
  } else if (transforms.length === 1) {
    if (pasteM) understood.push("paste the copied animation");
    return { actionId: null, understood, issues,
             transform: transforms[0] };
  }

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
    .replace(/-?\d+(\.\d+)?\s*(px|%|deg(ree)?s?|frames?|f)?/g, " ")
    .replace(/linear|hold|step|stepped|bezier|ease|eased|eases|in_out|smooth|smoothly|auto|automatic|flat|level|unify|unified|link|linked|break|broken|independent|separate|reset|resetting|convert|export|delete|remove|anticipation|overshoot|incoming|outgoing|interpolation|interp|reverse|reversed|stagger|staggered|staggering|distribute|distributed|distributing|evenly|ripple|rippled|rippling|paste|duplicate|duplicating|faster|slower|twice|half|speed|quicker|fast|slow|times|by|subsequent|each|group|groups|channels?|copied|copy/gi, " ");
  const left = masked.match(/[a-z]{4,}/gi)
    ?.filter((w) => w.toLowerCase() !== "with" && w.toLowerCase() !== "from") ?? [];
  if (left.length) {
    issues.push(`didn't understand: ${left.join(", ")} — supported: ` +
      "interp modes, named easings, smooth/unify/break/reset " +
      "tangents, set value, convert for export, delete, " +
      "scale/reverse/stagger/distribute/ripple/paste/duplicate");
  }
  return { actionId, understood, issues };
}

/* ── AVEP-2-I3: transform-intent resolution ─────────────────────── */

const WORD_NUM: Record<string, number> = {
  one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7,
  eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12,
};

/** Resolve a parsed transform intent against the ACTUAL committed
 * selection — canonical channel/key identities pinned at interpret
 * time — into one governed anim.transform op. Returns issues rather
 * than silently redirecting: missing clipboard, absent selection and
 * ambiguous parameters are all disclosed. */
export function transformGraphAction(
  clip: TimelineClip,
  detail: Pick<TimelineDetail, "fps_num" | "fps_den">,
  all: readonly { channelId: string; keyId: string; param: string }[],
  spec: TransformSpec,
  clipboard: AnimClipboardData | null,
  clipLocal: number,
): { action: GraphAction | null; issues: string[] } {
  const issues: string[] = [];
  const targets = groupTargets(clip, all);

  if (spec.family === "paste") {
    if (spec.offset !== undefined) {
      // Duplicate — copy the live selection and place at
      // first-selected + offset (clip-local display coordinate).
      if (!targets.length) {
        issues.push("nothing is selected to duplicate — select keys " +
          "in the curve graph or lanes first");
        return { action: null, issues };
      }
      const op = duplicateOp(clip, detail,
        all.map((k) => ({ channelId: k.channelId, keyId: k.keyId,
                          param: k.param })),
        spec.offset ?? 1);
      if (typeof op === "string") {
        issues.push(op);
        return { action: null, issues };
      }
      return {
        action: {
          id: "xform:duplicate",
          label: `Duplicate ${all.length} key(s)` +
            (spec.offset ? ` by ${spec.offset} frame(s)` : ""),
          why: "paste-family duplication — fresh key identities, " +
            "staged for approval",
          ops: [op],
        },
        issues,
      };
    }
    if (!clipboard) {
      issues.push("the animation clipboard is empty — copy keys " +
        "with the 'copy' button in keyframe ops first");
      return { action: null, issues };
    }
    return {
      action: {
        id: "xform:paste",
        label: `Paste ${clipboard.key_count} copied key(s) at ` +
          `frame ${Math.round(clipLocal)}`,
        why: "versioned clipboard payload — the planner validates " +
          "rate conversion, domains and collisions",
        ops: [opAnimTransform(clip.id, {
          family: "paste",
          data: clipboard as unknown as Record<string, unknown>,
          atFrame: Math.round(clipLocal), frameDomain: "clip_local",
        })],
      },
      issues,
    };
  }

  if (!targets.length) {
    issues.push("no keyframes are selected — the operation needs " +
      "selected keys to transform");
    return { action: null, issues };
  }
  const fields: Parameters<typeof opAnimTransform>[1] = {
    family: spec.family, targets,
    ...(spec.factor !== undefined ? { factor: spec.factor } : {}),
    ...(spec.interval !== undefined ? { interval: spec.interval } : {}),
    ...(spec.delta !== undefined ? { delta: spec.delta } : {}),
  };
  const label = spec.family === "scale"
    ? `Scale ${all.length} key(s) ×${spec.factor}`
    : spec.family === "reverse"
      ? `Reverse ${all.length} key(s)`
      : spec.family === "stagger"
        ? `Stagger ${targets.length} channel group(s) by ` +
          `${spec.interval}f`
        : spec.family === "distribute"
          ? `Distribute ${all.length} key(s) evenly`
          : `Ripple by ${spec.delta}f`;
  return {
    action: {
      id: `xform:${spec.family}`, label,
      why: "anim.transform — one governed op, validated as the final " +
        "simultaneous arrangement",
      ops: [opAnimTransform(clip.id, fields)],
    },
    issues,
  };
}
