/** AVEP-4-I2 (J) — bounded masking intent → typed governed plan.
 *
 * Same rule as every assistant grammar: deterministic parsing only,
 * recognized spans consumed verbatim, contradictions/ambiguity become
 * explicit issues, leftover meaningful words are reported. The output
 * is an ORDERED plan of governed commands — each step previews and
 * commits through the mask bridge only on explicit approval. A mask
 * binds to the selected clip (its stack membership); the create
 * step's mask id resolves AFTER it commits (steps execute strictly
 * in order). No external AI, no segmentation claims — 'mask the
 * subject' parses the span but the geometry is the recommended
 * default or the user's supplied coordinates, never a detection.
 *
 * Supported intent (documented grammar):
 *   trigger    mask | masking | matte | rotoscope | roto | unmask —
 *              requires a mask-domain word so 'track …'/'camera …'
 *              never route here
 *   create     (a) (new) rectangle|rect | ellipse|oval | polygon |
 *              bezier mask — defaults to a centered source-space
 *              shape; polygon accepts supplied points:
 *              'polygon with vertices (x,y) (x,y) (x,y)…'
 *   props      feather (by|to) N(px) | expand by N | contract by N |
 *              expansion N | opacity N(%) | invert(ed) |
 *              add|subtract|intersect (combine) mode |
 *              enable(d) | disable(d)
 *   stack      move up|down | top|bottom of the stack | duplicate |
 *              delete|remove | rename to '…'|named '…'
 *   keys       key(frame) at frame N | animate geometry between
 *              frame A and frame B (authored holds at both ends —
 *              editing the keys is manual work afterwards)
 *   correct    pin (a) correction at frame N | pin the evaluated
 *              geometry here (at the selected frame)
 *   bind       attach|bind to (the) track 'NAME'|target | unbind |
 *              track link off
 *   policy     hold the last valid transform when tracking is lost |
 *              use authored geometry when lost | refuse when lost —
 *              binding lost_policy, honest three-way vocabulary
 *
 * Every step is a governed mask.* command; a proposal never
 * auto-commits and no step touches tracking rows (binding reads the
 * track; it never writes it).
 */

import type { MaskOp, MaskShape } from "../anim/maskBridge";

/** 'mask' alone is too weak a trigger for lane requests — but the
 * mask domain has no other vocabulary collision ('mask' never means
 * a track or a camera), so a bare mask/masking/matte/roto trigger is
 * safe; the unmask verb deletes. */
export const MASK_TRIGGER =
  /\bmasks?\b|\bmasking\b|\bmatte\b|\brotoscop\w*\b|\broto\b|\bunmask\b/i;
/** Guard: prompts naming tracking or a camera keep their own
 * grammars — 'bind the mask to track X' is mask intent, but 'mask
 * on camera X' is ambiguous; tracked-target prompts without 'mask'
 * never land here anyway because the trigger requires a mask word. */
export const MASK_GUARD =
  /\b(?:audio|video|title|text)\s+mask\b/i;

export interface MaskOverrides {
  createKind?: "rect" | "ellipse" | "polygon" | "bezier";
  polygonPoints?: [number, number][];
  feather?: number;
  expand?: number;          // + = expand, − = contract
  opacity?: number;
  invert?: boolean;
  combine?: "add" | "subtract" | "intersect";
  enable?: boolean;
  disable?: boolean;
  move?: "up" | "down" | "top" | "bottom";
  duplicate?: boolean;
  delete?: boolean;
  name?: string;
  keyFrame?: number;        // single key add at frame N
  animFrom?: number;        // animate geometry between A and B
  animTo?: number;
  correctFrame?: number;    // -1 = the selected frame
  bindTrack?: string;       // literal track name/id from quotes
  bindAny?: boolean;        // 'attach to the track' — panel resolves
  unbind?: boolean;
  lostPolicy?: "hold_last" | "use_authored" | "refuse";
}

export interface MaskIntent {
  overrides: MaskOverrides;
  understood: string[];
  issues: string[];
}

const STOPWORDS = new Set([
  "a", "an", "the", "it", "to", "of", "in", "on", "at", "my", "me",
  "do", "make", "use", "with", "for", "over", "last", "please", "and",
  "this", "that", "clip", "clips", "object", "objects", "target",
  "targets", "add", "apply", "want", "like", "would", "from", "by",
  "into", "onto", "across", "about", "around", "some", "just", "can",
  "could", "should", "i", "give", "set", "put", "its", "then", "them",
  "is", "be", "your", "you", "we", "let", "frame", "frames", "second",
  "seconds", "sec", "secs", "have", "has", "as", "new", "named",
  "called", "when", "while", "keep", "keeps", "where", "selected",
  "selection", "current", "currently", "amount", "specified",
]);

export function parseMaskIntent(text: string): MaskIntent {
  const understood: string[] = [];
  const issues: string[] = [];
  const overrides: MaskOverrides = {};
  const consumed: Array<[number, number]> = [];
  const eat = (m: RegExpMatchArray | null): boolean => {
    if (m && m.index !== undefined) {
      consumed.push([m.index, m.index + m[0].length]);
      return true;
    }
    return false;
  };
  const free = (m: RegExpMatchArray | null) =>
    (m && !consumed.some(([a, b]) =>
      m.index! < b && m.index! + m[0].length > a) ? m : null);

  const trig = text.match(MASK_TRIGGER);
  const isUnmask = trig !== null && /\bunmask\b/i.test(trig[0]);
  if (isUnmask) {
    overrides.delete = true;
    understood.push("delete the mask");
  }

  /* ── create kind ────────────────────────────────────────────── */
  const rectW = free(text.match(
    /\b(?:a |an |new |another )?(?:rectangle|rect) (?:mask\b|shape\b)|\brectangular mask\b/i));
  const ellW = free(text.match(
    /\b(?:a |an |new |another )?(?:ellipse|oval|circle|elliptical) (?:mask\b|shape\b)|\belliptical mask\b/i));
  const polyW = free(text.match(
    /\b(?:a |an |new |another )?polygon(?:al)? (?:mask\b|shape\b)|\bpolygon mask\b/i));
  const bezW = free(text.match(
    /\b(?:a |an |new |another )?b[eé]zier (?:mask\b|shape\b)|\bbezier mask\b|\bspline mask\b/i));
  const kinds = [rectW && "rect", ellW && "ellipse",
                 polyW && "polygon", bezW && "bezier"]
    .filter(Boolean) as string[];
  if (kinds.length > 1) {
    issues.push("several shape kinds given — say one " +
      "(rectangle, ellipse, polygon or bezier)");
    [rectW, ellW, polyW, bezW].forEach(eat);
  } else if (kinds.length) {
    overrides.createKind = kinds[0] as MaskOverrides["createKind"];
    understood.push(`create a ${overrides.createKind} mask`);
    [rectW, ellW, polyW, bezW].forEach(eat);
  } else {
    const bare = free(text.match(
      /\b(?:create|add|make|new|draw|another) (?:a |an |new )?mask\b/i));
    if (bare) {
      overrides.createKind = "rect";      // recommended default
      understood.push("create a mask (default shape: rectangle)");
      eat(bare);
    }
  }

  /* supplied polygon vertices — '(x,y) (x,y)…' or 'x,y x,y…' */
  const pts: [number, number][] = [];
  const coordRe = /\(?\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)?/g;
  let cm: RegExpExecArray | null;
  while ((cm = coordRe.exec(text)) !== null) {
    pts.push([Number(cm[1]), Number(cm[2])]);
    consumed.push([cm.index, cm.index + cm[0].length]);
  }
  if (pts.length) {
    if (pts.length >= 3) {
      overrides.polygonPoints = pts;
      if (!overrides.createKind) {
        overrides.createKind = "polygon";
        understood.push("create a polygon mask");
      }
      understood.push(`with ${pts.length} supplied vertices`);
    } else {
      issues.push("a polygon needs at least 3 vertices — " +
        `only ${pts.length} point(s) given`);
    }
  }

  /* ── numeric property overrides ─────────────────────────────── */
  const MID = /(?:\s+(?:the|this|that|it|mask|by|to|of|and))*/;
  const feather = free(text.match(new RegExp(
    `\\bfeather(?:ed|ing)?${MID.source}\\s*(\\d+(?:\\.\\d+)?)` +
    `\\s*(?:px|pixels?)?\\b`, "i")));
  if (feather) {
    overrides.feather = Number(feather[1]);
    understood.push(`feather ${overrides.feather}px`);
    eat(feather);
  }
  const expand = free(text.match(new RegExp(
    `\\b(?:expand(?:s|ed|ing)?|grow)${MID.source}\\s*` +
    `(\\d+(?:\\.\\d+)?)\\s*(?:px|pixels?)?\\b`, "i")));
  const contract = free(text.match(new RegExp(
    `\\b(?:contract(?:s|ed|ing)?|shrink)${MID.source}\\s*` +
    `(\\d+(?:\\.\\d+)?)\\s*(?:px|pixels?)?\\b`, "i")));
  if (expand && contract) {
    issues.push("both expand and contract — say one amount");
    eat(expand); eat(contract);
  } else if (expand) {
    overrides.expand = Number(expand[1] ?? expand[2]);
    understood.push(`expand by ${overrides.expand}px`);
    eat(expand);
  } else if (contract) {
    overrides.expand = -Number(contract[1] ?? contract[2]);
    understood.push(`contract by ${-overrides.expand}px`);
    eat(contract);
  }
  const opacity = free(text.match(
    /\bopacity\s*(?:of|=|to)?\s*(\d+(?:\.\d+)?)\s*(?:%|percent\b|pct\b)?/i));
  if (opacity) {
    const raw = Number(opacity[1]);
    const v = raw > 1 ? raw / 100 : raw;
    if (!(v >= 0 && v <= 1)) {
      issues.push(`opacity '${opacity[1]}' must be within 0–1 ` +
        "(or 0–100%)");
    } else {
      overrides.opacity = v;
      understood.push(`opacity ${v}`);
    }
    eat(opacity);
  }

  /* ── invert / combine ───────────────────────────────────────── */
  const inv = free(text.match(
    /\binvert(?:ed|s|ing)?\b|\binside[\s-]?out\b|\bcut[\s-]?out\b/i));
  if (inv) {
    overrides.invert = true;
    understood.push("invert the mask");
    eat(inv);
  }
  const sub = free(text.match(/\bsubtract(?:ive)?\b|\bminus\b/i));
  const inter = free(text.match(/\bintersect(?:ion)?\b/i));
  const addM = free(text.match(/\badditive\b|\bunion\b/i));
  const combos = [sub && "subtract", inter && "intersect",
                  addM && "add"].filter(Boolean);
  if (combos.length > 1) {
    issues.push("conflicting combine modes — say add, subtract " +
      "or intersect");
    [sub, inter, addM].forEach(eat);
  } else if (combos.length) {
    overrides.combine = combos[0] as MaskOverrides["combine"];
    understood.push(`combine: ${overrides.combine}`);
    [sub, inter, addM].forEach(eat);
  }

  /* ── enable / disable ───────────────────────────────────────── */
  const en = free(text.match(
    /\b(?:and )?enables?\b|\b(?:and )?enable (?:the |it|mask)\b|\benabled\b|\bturn (?:it |the mask )?on\b/i));
  const dis = free(text.match(
    /\b(?:and )?disables?\b|\b(?:and )?disable (?:the |it|mask)\b|\bdisabled\b|\bturn (?:it |the mask )?off\b/i));
  if (en && dis) {
    issues.push("both enable and disable — say one");
    eat(en); eat(dis);
  } else if (en) {
    overrides.enable = true;
    understood.push("enable the mask");
    eat(en);
  } else if (dis) {
    overrides.disable = true;
    understood.push("disable the mask");
    eat(dis);
  }

  /* ── stack ordering / duplicate / delete ────────────────────── */
  const mv = free(text.match(
    /\bmove (?:the mask |it )?(up|down)\b|\b(top|bottom) of (?:the )?stack\b|\bring (?:it |the mask )?to (?:the )?(top|bottom)\b/i));
  if (mv) {
    overrides.move =
      (mv[1] ?? mv[2] ?? mv[3]).toLowerCase() as NonNullable<
        MaskOverrides["move"]>;
    understood.push(`move ${overrides.move} in the stack`);
    eat(mv);
  }
  const dup = free(text.match(
    /\bduplicate\b|\bcopy (?:the |this |that )?mask\b|\bclone\b/i));
  if (dup) {
    overrides.duplicate = true;
    understood.push("duplicate the mask");
    eat(dup);
  }
  const del = free(text.match(
    /\bdelete (?:the |this |that )?mask\b|\bremove (?:the |this |that )?mask\b/i));
  if (del) {
    overrides.delete = true;
    understood.push("delete the mask");
    eat(del);
  }

  /* ── keys / animation ───────────────────────────────────────── */
  const anim = free(text.match(
    /\banimate\s+(?:the |mask |geometry |and )*between\s+(?:the )?frames?\s*(\d+)\s*(?:and|to|-)\s*(\d+)\b/i));
  const keyAt = free(text.match(
    /\bkey(?:frame)? (?:the )?(?:mask |geometry )?at (?:the )?frame\s*(\d+)\b|\badd (?:a )?key(?:frame)? at (?:the )?frame\s*(\d+)\b/i));
  if (anim && keyAt) {
    issues.push("both an animation range and a single key — say one");
    eat(anim); eat(keyAt);
  } else if (anim) {
    overrides.animFrom = Number(anim[1]);
    overrides.animTo = Number(anim[2]);
    understood.push(
      `animate geometry between frames ${anim[1]} and ${anim[2]}`);
    eat(anim);
  } else if (keyAt) {
    overrides.keyFrame = Number(keyAt[1] ?? keyAt[2]);
    understood.push(`key at frame ${overrides.keyFrame}`);
    eat(keyAt);
  }

  /* ── correction ─────────────────────────────────────────────── */
  const corr = free(text.match(
    /\b(?:correct|pin)(?:s|ed|ing)?(?:\s+a)?\s+(?:the )?(?:correction |mask |geometry |it )*(?:at |on )?(?:(?:the )?(?:selected |current )?frame\s*(\d+)|frame|here)\b/i));
  if (corr) {
    overrides.correctFrame = corr[1] !== undefined
      ? Number(corr[1]) : -1;
    understood.push(
      `pin a correction at ${corr[1] !== undefined
        ? `frame ${corr[1]}` : "the selected frame"}`);
    eat(corr);
  }

  /* ── binding ────────────────────────────────────────────────── */
  const holdLast = free(text.match(
    /\bhold (?:the )?last (?:valid |good )?(?:transform|position|track)\b|\bhold last valid\b/i));
  const useAuth = free(text.match(
    /\buse (?:the )?authored (?:geometry|shape) when lost\b|\bfall ?back to authored\b/i));
  const refuseLost = free(text.match(
    /\brefuse (?:to render )?when (?:the )?(?:track|tracking) (?:is )?lost\b|\brefuse when lost\b/i));
  const pols = [holdLast && "hold_last", useAuth && "use_authored",
                refuseLost && "refuse"].filter(Boolean);
  if (pols.length > 1) {
    issues.push("conflicting lost policies — say 'hold last valid'," +
      " 'use authored' or 'refuse when lost'");
    [holdLast, useAuth, refuseLost].forEach(eat);
  } else if (pols.length) {
    overrides.lostPolicy = pols[0] as MaskOverrides["lostPolicy"];
    understood.push(`lost policy: ${overrides.lostPolicy}`);
    [holdLast, useAuth, refuseLost].forEach(eat);
  }

  const bindNamed = free(text.match(
    /\b(?:attach|bind|link)(?:s|ed|ing)?\s+(?:the |this |that )?(?:mask )?to (?:the )?(?:track|target)\s+['"]([^'"]+)['"]/i));
  const bindAny = free(text.match(
    /\b(?:attach|bind|link)(?:s|ed|ing)?\s+(?:the |this |that )?(?:mask )?to (?:the |a )?(?:track|target)\b/i));
  const unbind = free(text.match(
    /\bunbind\b|\b(?:detach|unlink)(?:s|ed|ing)?\b|\btrack link off\b/i));
  if (unbind) {
    overrides.unbind = true;
    understood.push("unbind from the track");
    eat(unbind);
  } else if (bindNamed) {
    overrides.bindTrack = bindNamed[1];
    understood.push(`bind to track '${bindNamed[1]}'`);
    eat(bindNamed);
  } else if (bindAny) {
    overrides.bindAny = true;
    understood.push("bind to the tracked target");
    eat(bindAny);
  }

  /* ── name ───────────────────────────────────────────────────── */
  const named = free(text.match(
    /\b(?:named?|call(?:ed)?|rename to)\s+['"]([^'"]+)['"]/i));
  if (named) {
    overrides.name = named[1];
    understood.push(`named '${overrides.name}'`);
    eat(named);
  }

  eat(trig);   // deferred — verbs own their object words

  /* ── leftover meaningful words — reported, never dropped ────── */
  const masked = text.split("").map((c, i) =>
    consumed.some(([a, b]) => i >= a && i < b) ? " " : c).join("");
  const leftovers = masked.toLowerCase().match(/[a-z-]+/g)
    ?.filter((w) => w.length >= 4 && !STOPWORDS.has(w)) ?? [];
  const KNOWN = new Set([
    "mask", "masks", "masking", "matte", "rotoscope", "rotoscoping",
    "roto", "unmask", "rectangle", "rect", "rectangular", "ellipse",
    "oval", "circle", "elliptical", "polygon", "polygonal", "bezier",
    "spline", "shape", "shapes", "vertices", "vertex", "create",
    "draw", "another", "feather", "feathered", "feathering", "expand",
    "expands", "expanded", "expanding", "expansion", "grow", "contract",
    "contracts", "contracted", "contracting", "shrink", "opacity",
    "percent", "invert", "inverted", "inverting", "inside", "outside",
    "subtract", "subtractive", "minus", "intersect", "intersection",
    "additive", "union", "enable", "enables", "enabled", "disable",
    "disables", "disabled", "turn", "move", "down", "top", "bottom",
    "stack", "bring", "duplicate", "copy", "clone", "delete", "remove",
    "key", "keys", "keyframe", "keyframes", "animate", "animated",
    "between", "geometry", "correct", "corrected", "pin", "pinned",
    "here", "hold", "valid", "good", "transform", "position",
    "authored", "fallback", "fall", "refuse", "render", "lost",
    "attach", "attached", "attach", "bind", "bound", "link", "linked",
    "track", "tracks", "tracked", "tracking", "target", "unbind",
    "detach", "unlink", "rename",
    "what", "which", "none",
  ]);
  const unknown = leftovers.filter((w) => !KNOWN.has(w));
  if (unknown.length) {
    issues.push(`didn't understand: ${unknown
      .map((w) => `'${w}'`).join(", ")} — supported wording: ` +
      "'create a rectangle/ellipse/polygon/bezier mask', 'feather " +
      "by 12', 'expand/contract by N', 'opacity 60%', 'invert', " +
      "'subtract', 'enable/disable', 'move up/down', 'duplicate', " +
      "'delete the mask', 'key at frame N', 'animate between " +
      "frames A and B', 'pin correction at frame N', 'bind to track " +
      "\"name\"', 'unbind', 'hold last valid / use authored / " +
      "refuse when lost'");
  }
  return { overrides, understood, issues };
}

/* ── the typed plan ──────────────────────────────────────────────── */

export interface MaskPlanStep {
  /** governed command type (maskBridge.MASK_COMMAND_TYPES). */
  command: string;
  /** human-readable summary for the approval card. */
  label: string;
}

export interface MaskPlan {
  ok: boolean;
  steps: MaskPlanStep[];
  /** staged mask.* ops for the ops step. */
  ops: MaskOp[];
  /** mask.create payload (null when acting on an existing mask). */
  create: {
    shape: MaskShape;
    name?: string;
    enabled?: boolean;
    opacity?: number; feather?: number; expansion?: number;
    inverted?: boolean; combine?: "add" | "subtract" | "intersect";
  } | null;
  /** reorder target order for the reorder step (null = none). */
  reorder: string[] | null;
  /** mask.delete target (existing-mask plans only). */
  delete?: boolean;
  /** duplicate target (existing-mask plans only). */
  duplicate?: boolean;
  /** existing-mask target resolved at interpret time. */
  targetMaskId: string | null;
  explain: string[];
  issues: string[];
}

/** Plan the governed mask steps for an intent.
 * Steps: [mask.create?] → [mask.ops?] → [mask.reorder?] →
 * [mask.duplicate?] → [mask.delete?] — the ops/reorder steps' mask
 * id resolves after create commits. */
export function planMask(
  intent: MaskIntent,
  ctx: {
    /** the clip's current ordered stack. */
    masks: { id: string; name: string; enabled: boolean;
             revision: number; kind: string }[];
    /** shared store selection (editMaskId) — the plan's target. */
    selectedMaskId: string | null;
    /** clip-local source frame at the playhead. */
    srcFrame: number;
    /** source geometry — for create defaults + polygon verts. */
    sourceW: number;
    sourceH: number;
    /** same-source bindable tracks (name resolution for 'bind to
     * track X'). */
    tracks: { id: string; name: string; kind: string }[];
    /** evaluated shape at the playhead — needed by pin-correction. */
    evalShape?: MaskShape | null;
  },
): MaskPlan {
  const o = intent.overrides;
  const empty: MaskPlan = { ok: false, steps: [], ops: [],
    create: null, reorder: null, targetMaskId: null, explain: [],
    issues: [...intent.issues] };
  if (intent.issues.length) return empty;

  const sel = ctx.masks.find((m) => m.id === ctx.selectedMaskId)
    ?? ctx.masks[0] ?? null;
  const needCreate = !!o.createKind;
  const W = Math.max(1, ctx.sourceW), H = Math.max(1, ctx.sourceH);
  const explain: string[] = [];
  const ops: MaskOp[] = [];
  const steps: MaskPlanStep[] = [];

  /* ── delete — its own plan (no create/ops steps) ────────────── */
  if (o.delete) {
    if (!sel) {
      empty.issues.push("nothing to delete — no mask exists on " +
        "this clip yet");
      return empty;
    }
    return { ok: true,
      steps: [{ command: "mask.delete",
        label: `delete mask '${sel.name || sel.id}'` }],
      ops: [], create: null, reorder: null, delete: true,
      targetMaskId: sel.id,
      explain: ["Delete the mask — its keyframes and binding go " +
        "with it (undo restores the committed state)"],
      issues: [] };
  }

  /* ── duplicate — its own step on the existing target ────────── */
  if (o.duplicate && !needCreate) {
    if (!sel) {
      empty.issues.push("nothing to duplicate — no mask exists " +
        "on this clip yet");
      return empty;
    }
    return { ok: true,
      steps: [{ command: "mask.duplicate",
        label: `duplicate mask '${sel.name || sel.id}'` }],
      ops: [], create: null, reorder: null, duplicate: true,
      targetMaskId: sel.id,
      explain: ["Duplicate the mask onto the same clip's stack — " +
        "the copy carries the doc but not the row identity"],
      issues: [] };
  }

  /* ── create ─────────────────────────────────────────────────── */
  let create: MaskPlan["create"] = null;
  if (needCreate) {
    const kind = o.createKind!;
    let shape: MaskShape;
    if (kind === "polygon" && o.polygonPoints) {
      shape = { kind: "polygon", polygon: {
        fill_rule: "nonzero",
        vertices: o.polygonPoints.map(([x, y], i) =>
          ({ id: `v${i}`, x, y })) } };
    } else if (kind === "polygon") {
      const cx = W / 2, cy = H / 2, qw = W / 8, qh = H / 8;
      shape = { kind: "polygon", polygon: {
        fill_rule: "nonzero",
        vertices: [
          { id: "v0", x: cx - qw, y: cy - qh },
          { id: "v1", x: cx + qw, y: cy - qh },
          { id: "v2", x: cx, y: cy + qh }] } };
    } else if (kind === "ellipse") {
      shape = { kind: "ellipse", ellipse: {
        cx: W / 2, cy: H / 2, rx: W / 8, ry: H / 8,
        rotation_deg: 0 } };
    } else if (kind === "bezier") {
      const cx = W / 2, cy = H / 2, rx = W / 8, ry = H / 8;
      shape = { kind: "bezier", bezier: { anchors: [
        { id: "a", x: cx + rx, y: cy,
          in: [cx + rx, cy - ry / 2], out: [cx + rx, cy + ry / 2],
          mode: "corner" },
        { id: "b", x: cx - rx, y: cy,
          in: [cx - rx, cy + ry / 2], out: [cx - rx, cy - ry / 2],
          mode: "corner" }] } };
    } else {
      shape = { kind: "rect", rect: {
        cx: W / 2, cy: H / 2, w: W / 4, h: H / 4,
        rotation_deg: 0 } };
    }
    create = { shape, enabled: true,
      ...(o.name ? { name: o.name } : {}),
      ...(o.opacity !== undefined ? { opacity: o.opacity } : {}),
      ...(o.feather !== undefined ? { feather: o.feather } : {}),
      ...(o.expand !== undefined ? { expansion: o.expand } : {}),
      ...(o.invert !== undefined ? { inverted: o.invert } : {}),
      ...(o.combine !== undefined ? { combine: o.combine } : {}) };
    steps.push({ command: "mask.create",
      label: `create a ${kind} mask` +
        (o.name ? ` named '${o.name}'` : "") });
    explain.push(
      `Create an enabled maskshape/v1 ${kind} on this clip's stack ` +
      `— centered default geometry in ${W}×${H} source px ` +
      (o.polygonPoints ? "with the supplied vertices " : "") +
      "(edit it in the Masking panel afterwards).");
  } else if (!sel) {
    empty.issues.push("no mask exists on this clip — say 'create " +
      "a rectangle mask' (or another shape) first");
    return empty;
  }

  /* ── ops — props + keys + binding on the resolved target ────── */
  const props: Record<string, unknown> = {};
  const touched: string[] = [];
  if (!needCreate && o.feather !== undefined) {
    props.feather = o.feather; touched.push(`feather ${o.feather}px`);
  }
  if (!needCreate && o.expand !== undefined) {
    props.expansion = o.expand;
    touched.push(`expansion ${o.expand}px`);
  }
  if (!needCreate && o.opacity !== undefined) {
    props.opacity = o.opacity; touched.push(`opacity ${o.opacity}`);
  }
  if (!needCreate && o.invert !== undefined) {
    props.inverted = o.invert; touched.push("inverted");
  }
  if (!needCreate && o.combine !== undefined) {
    props.combine = o.combine; touched.push(`combine ${o.combine}`);
  }
  if (!needCreate && o.name) {
    props.name = o.name; touched.push(`name '${o.name}'`);
  }
  if (touched.length) {
    ops.push({ op: "props.set", ...props });
    explain.push(`Properties: ${touched.join(", ")}`);
  }
  if (o.enable && !needCreate) {
    ops.push({ op: "enable", value: true });
    explain.push("Enable the mask — an enabled member feeds the " +
      "clip's alpha in export");
  }
  if (o.disable && !needCreate) {
    ops.push({ op: "enable", value: false });
    explain.push("Disable the mask — committed but inert");
  }
  if (o.keyFrame !== undefined) {
    ops.push({ op: "key.add", channel: "geometry",
      frame: o.keyFrame, id: `asst-${o.keyFrame}`,
      interp: "hold", origin: "manual",
      shape: ctx.evalShape ?? undefined });
    explain.push(`Geometry key at frame ${o.keyFrame} holding the ` +
      "evaluated shape — edit it afterwards to change the motion");
  }
  if (o.animFrom !== undefined && o.animTo !== undefined) {
    const [a, b] = o.animFrom <= o.animTo
      ? [o.animFrom, o.animTo] : [o.animTo, o.animFrom];
    ops.push({ op: "key.add", channel: "geometry", frame: a,
      id: `asst-${a}`, interp: "linear", origin: "manual",
      shape: ctx.evalShape ?? undefined });
    ops.push({ op: "key.add", channel: "geometry", frame: b,
      id: `asst-${b}`, interp: "hold", origin: "manual",
      shape: ctx.evalShape ?? undefined });
    explain.push(`Geometry keys at frames ${a} and ${b} — the ` +
      "animation is authored by editing each key's shape " +
      "afterwards; the assistant never invents a trajectory");
  }
  if (o.correctFrame !== undefined) {
    if (!ctx.evalShape) {
      empty.issues.push("no evaluated geometry at this frame to " +
        "pin — the evaluation is unavailable; drag in the canvas " +
        "instead (the assistant never invents a shape)");
      return empty;
    }
    const cf = o.correctFrame < 0 ? ctx.srcFrame : o.correctFrame;
    ops.push({ op: "correct", frame: cf, shape: ctx.evalShape,
      id: `asst-corr-${cf}` });
    explain.push(`Pin the evaluated geometry at frame ${cf} as an ` +
      "authored correction (origin: manual)");
  }
  if (o.unbind) {
    ops.push({ op: "unbind" });
    explain.push("Unbind — the mask's authored geometry applies " +
      "again (the binding doc stays for a later re-bind)");
  } else if (o.bindTrack || o.bindAny) {
    let tid: string | null = null;
    if (o.bindTrack) {
      const t = ctx.tracks.find(
        (t) => t.name === o.bindTrack || t.id === o.bindTrack);
      if (!t) {
        empty.issues.push(`no same-source track named ` +
          `'${o.bindTrack}' — the Masking panel lists bindable ` +
          "targets (a binding only reads a track on the clip's " +
          "own source)");
        return empty;
      }
      tid = t.id;
    } else {
      tid = ctx.tracks[0]?.id ?? null;
      if (!tid) {
        empty.issues.push("no track exists on this source yet — " +
          "say 'track this object' first, then bind");
        return empty;
      }
      explain.push(`Resolved 'the tracked target' to ` +
        `'${ctx.tracks[0].name || tid}'`);
    }
    ops.push({ op: "bind", track_id: tid, ref_frame: ctx.srcFrame });
    explain.push(`Bind to the track — ref anchored at source ` +
      `frame ${ctx.srcFrame}; the mask follows the tracked ` +
      "transform, never overwrites tracking rows");
  }
  if (o.lostPolicy) {
    ops.push({ op: "binding.update", lost_policy: o.lostPolicy });
    explain.push(`Lost policy '${o.lostPolicy}' — ` +
      (o.lostPolicy === "hold_last"
        ? "the last valid tracked transform holds while the " +
          "target is lost"
        : o.lostPolicy === "use_authored"
          ? "authored keyframes take over while the target is lost"
          : "export refuses the clip while the target is lost — " +
            "the failure is explicit, never a guessed frame"));
  }
  if (ops.length) {
    steps.push({ command: "mask.ops",
      label: `configure the mask (${ops.length} op(s))` });
  }

  /* ── reorder ────────────────────────────────────────────────── */
  let reorder: string[] | null = null;
  if (o.move && !needCreate) {
    const ids = ctx.masks.map((m) => m.id);
    const i = ids.indexOf(sel!.id);
    if (o.move === "up" && i > 0) {
      [ids[i - 1], ids[i]] = [ids[i], ids[i - 1]];
    } else if (o.move === "down" && i >= 0 && i < ids.length - 1) {
      [ids[i], ids[i + 1]] = [ids[i + 1], ids[i]];
    } else if (o.move === "top") {
      ids.splice(i, 1); ids.unshift(sel!.id);
    } else if (o.move === "bottom") {
      ids.splice(i, 1); ids.push(sel!.id);
    }
    if (ids.join() !== ctx.masks.map((m) => m.id).join()) {
      reorder = ids;
      steps.push({ command: "mask.reorder",
        label: `move the mask ${o.move} in the stack` });
      explain.push("Stack order is alpha-combination order — " +
        "later members combine over earlier ones");
    } else {
      explain.push(`already at the ${o.move} of the stack — no ` +
        "reorder step needed");
    }
  }

  if (!steps.length) {
    empty.issues.push("nothing to do — say 'create a rectangle " +
      "mask', 'feather by 12', 'invert', 'bind to track \"name\"', " +
      "'animate between frames A and B', or another supported " +
      "mask request");
    return empty;
  }
  return { ok: true, steps, ops, create, reorder,
    targetMaskId: needCreate ? null : sel!.id,
    explain, issues: [] };
}
