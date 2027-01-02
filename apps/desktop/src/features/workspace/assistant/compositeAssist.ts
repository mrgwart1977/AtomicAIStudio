/** AVEP-4-I5 (J) — bounded compositing intent → typed governed plan.
 *
 * Same rule as every assistant grammar: deterministic parsing only,
 * recognized spans consumed verbatim, contradictions/ambiguity become
 * explicit issues, leftover meaning is reported — never a guessed
 * mutation. The output is an ORDERED plan of governed commands
 * (timeline.composite.* plus supporting timeline commands); each
 * governed step previews and commits only on explicit approval, and
 * presentation steps (navigate/explain) execute as disclosed
 * workspace actions — never unreviewed side effects.
 *
 * The twelve mandated recipe intents:
 *   foreground_over_background · subject_isolation · tracked_overlay
 *   screen_light · additive_glow · shadow_layer
 *   alpha_matte · inverted_matte · luminance_reveal
 *   animated_reveal · camera_framed · reset_composition
 *
 * Supported intent (documented grammar):
 *   trigger   composite|compositing|blend|alpha matte|luma|track
 *             matte|matte mode|screen|additive|glow|shadow|reveal|
 *             wipe|overlay|foreground — composite-domain vocabulary;
 *             a bare 'matte'/'mask' keeps routing to the mask grammar
 *   source    matte (from|using|with|of) (the) clip below|above |
 *             matte (from|using|with|of) '<id-suffix>'
 *             (default: the layer directly below — the canonical
 *             stacking order makes it the natural matte source)
 *
 * No external AI, no auto-commit, no segmentation/detection claims —
 * 'isolate the subject' binds an ALPHA MATTE to a chosen source;
 * authoring the subject's matte content is the user's Tracking work.
 */

import type {
  CompositeBlendMode, CompositeMatteMode,
} from "../../../api/types";
import {
  type CompositeOp,
} from "../compositing/compositeBridge";

export const COMPOSITE_TRIGGER =
  /\bcomposit|\bblend(?:ing)?\b|\balpha[ -]?matte\b|\bluma\b|\bluminan\w*\b|\btrack[ -]?matte\b|\bmatte[ -]?mode\b|\binvert\w*\s+(?:alpha\s+)?matte\b|\bscreen\b|\badditiv\w*\b|\bglow\b|\bshadow\b|\bmultiply\b|\bdarken\b|\blighten\b|\bdifference\b|\breveal\b|\bwipe\b|\bforeground\b/i;

/** Mask-authoring prompts keep their own grammar — 'feather the mask',
 * 'mask out the sky' are mask intent, never compositing. A prompt that
 * names BOTH domains is ambiguous (an issue, not a silent pick). */
export const COMPOSITE_MASK_GUARD =
  /\bmask(?:s|ing)?\b|\broto(?:scop\w*)?\b|\bbezier\b|\bfeather\b|\binpaint\w*\b/i;

export interface CompositeOverrides {
  /** raw source-hint text: 'below' | 'above' | an id suffix/name —
   * resolved in planComposite against the live candidate list. */
  sourceHint?: string;
}

export interface CompositeIntent {
  recipe: CompositeRecipeId | null;
  overrides: CompositeOverrides;
  understood: string[];
  issues: string[];
}

export const COMPOSITE_RECIPE_IDS = [
  "foreground_over_background", "subject_isolation", "tracked_overlay",
  "screen_light", "additive_glow", "shadow_layer",
  "alpha_matte", "inverted_matte", "luminance_reveal",
  "animated_reveal", "camera_framed", "reset_composition",
] as const;
export type CompositeRecipeId = (typeof COMPOSITE_RECIPE_IDS)[number];

export const COMPOSITE_RECIPE_LABELS: Record<CompositeRecipeId, string> = {
  foreground_over_background: "Foreground over background",
  subject_isolation: "Subject isolation",
  tracked_overlay: "Tracked overlay",
  screen_light: "Screen light effect",
  additive_glow: "Additive glow layer",
  shadow_layer: "Shadow layer",
  alpha_matte: "Alpha matte",
  inverted_matte: "Inverted matte",
  luminance_reveal: "Luminance reveal",
  animated_reveal: "Animated reveal",
  camera_framed: "Camera-framed composition",
  reset_composition: "Reset composition",
};

const RECIPE_WORDS: Array<[RegExp, CompositeRecipeId, string]> = [
  /* order is precedence: reset/inverted/luma before their broader
   * siblings; blends before the generic 'over/foreground' recipe. */
  [/\breset\b[^.]*\b(?:composit\w*|blend|layer|matte)\b|\bclear\b[^.]*\b(?:composit\w*|matte|blend)\b/i,
    "reset_composition", "reset composition"],
  [/\binvert\w*\s+(?:alpha[ -]?)?matte\b|\bmatte\b[^.]*\binvert/i,
    "inverted_matte", "inverted matte"],
  [/\balpha[ -]?matte\b|\bmatte\b[^.]*\balpha\b/i,
    "alpha_matte", "alpha matte"],
  [/\bluma\b|\bluminan\w*|\bbrightness\s+(?:key|matte)\b/i,
    "luminance_reveal", "luminance reveal"],
  [/\banimated\s+(?:reveal|matte|wipe)\b|\breveal\b|\bwipe\b/i,
    "animated_reveal", "animated reveal"],
  [/\btracked\s+overlay\b|\boverlay\b[^.]*\btrack|\btrack\w*\b[^.]*overlay\b/i,
    "tracked_overlay", "tracked overlay"],
  [/\bsubject\s+isolat|\bisolat\w*\s+(?:the\s+)?subject|\bcut\s*out\s+(?:the\s+)?subject|\bsubject\b[^.]*\bmatte/i,
    "subject_isolation", "subject isolation"],
  [/\bscreen\b/i, "screen_light", "screen light effect"],
  [/\badditiv\w*\b|\bglow\b|\badd\s+(?:the\s+)?(?:blend|layer)/i,
    "additive_glow", "additive glow layer"],
  [/\bshadow\b|\bmultiply\b|\bdarken\b/i,
    "shadow_layer", "shadow layer"],
  [/\bcamera[- ]?fram|\bframe\w*\b[^.]*\bcamera\b|\bcamera\b[^.]*\bcompos/i,
    "camera_framed", "camera-framed composition"],
  [/\bover\b|\bforeground\b|\bon\s+top\b|\bcomposit\w*\b|\blighten\b|\bdifference\b|\bblend\b/i,
    "foreground_over_background", "foreground over background"],
];

const SOURCE_HINT =
  /\bmatte\b[^.]*?\b(?:from|using|with|of)\s+(?:the\s+)?(?:clip\s+(below|above)|'([^']+)'|"([^"]+)"|(\w{4,}))/i;

/** Parse `text` against the compositing grammar. Never invents a
 * recipe: no match → recipe:null + the prompt's meaning is reported,
 * not reinterpreted. */
export function parseCompositeIntent(text: string): CompositeIntent {
  const understood: string[] = [];
  const issues: string[] = [];
  const overrides: CompositeOverrides = {};
  let recipe: CompositeRecipeId | null = null;

  for (const [re, id, label] of RECIPE_WORDS) {
    const m = text.match(re);
    if (!m) continue;
    if (recipe && recipe !== id) {
      /* the generic catch-all is a fallback, not a competing intent —
       * 'reset the composition' matching 'composition' is precedence,
       * never ambiguity. */
      if (id === "foreground_over_background") continue;
      issues.push(`mentions both '${label}' and ` +
        `'${COMPOSITE_RECIPE_LABELS[recipe]}' — say one ` +
        "compositing action at a time");
      continue;
    }
    if (recipe === id) continue;
    recipe = id;
    understood.push(`recipe: ${label}`);
  }

  if (COMPOSITE_MASK_GUARD.test(text)) {
    issues.push("the prompt names mask-authoring vocabulary — mask " +
      "edits route to the mask grammar; compositing mattes bind an " +
      "existing clip's alpha/luma, they never author masks");
  }

  const s = text.match(SOURCE_HINT);
  if (s) {
    const hint = (s[1] ?? s[2] ?? s[3] ?? s[4])!.toLowerCase();
    overrides.sourceHint = hint;
    understood.push(`matte source: ${hint === "below" || hint === "above"
      ? `the clip ${hint}` : `'${hint}'`}`);
  }

  /* a blend recipe AND a matte recipe in one prompt is honest to
   * plan together — both steps land in order. */
  if (!recipe) {
    issues.push("no compositing action recognized — supported: " +
      "foreground over background · subject isolation · tracked " +
      "overlay · screen light · additive glow · shadow layer · " +
      "alpha matte · inverted matte · luminance reveal · animated " +
      "reveal · camera-framed composition · reset composition");
  }
  return { recipe, overrides, understood, issues };
}

/* ── plan ────────────────────────────────────────────────────────── */

export interface CompositePlanStep {
  label: string;
  /** governed command type, or null = presentation action. */
  command: string | null;
  ops?: CompositeOp[];
  /** full payload for non-ops commands. */
  payload?: Record<string, unknown>;
  /** presentation actions. */
  navTab?: string;
  explain?: string[];
}

export interface CompositePlan {
  ok: boolean;
  recipe: CompositeRecipeId | null;
  steps: CompositePlanStep[];
  targetClipId: string | null;
  sourceClipId: string | null;
  explain: string[];
  issues: string[];
}

export interface CompositePlanCtx {
  /** the selected layer's committed state at interpret time. */
  clipId: string;
  hasLayer: boolean;
  layerEnabled: boolean;
  locked: boolean;
  blendMode: CompositeBlendMode;
  matteMode: CompositeMatteMode;
  /** matte-source candidates in stacking order (top→bottom relative
   * to the layer): id + display label. */
  belowId: string | null;
  aboveId: string | null;
  candidates: { id: string; label: string }[];
  /** timeline pin fields the payloads embed (interpret-time pin —
   * drift refuses honestly at commit). */
  timelineId: string;
  pin: Record<string, unknown>;
  /** clip-local frame span for animation ramps (~1 s of clip). */
  rampFrames: number;
}

const MATTE_RECIPE_MODE: Partial<Record<CompositeRecipeId,
    CompositeMatteMode>> = {
  subject_isolation: "alpha",
  alpha_matte: "alpha",
  inverted_matte: "alpha_inv",
  luminance_reveal: "luma",
  animated_reveal: "luma",
};

const BLEND_RECIPE_MODE: Partial<Record<CompositeRecipeId,
    CompositeBlendMode>> = {
  screen_light: "screen",
  additive_glow: "add",
  shadow_layer: "multiply",
};

/** Plan the governed composite steps for an intent. Steps:
 * [composite.set?] → [composite.matte?] → [anim.batch?] →
 * [composite.reset?] → presentation (nav/explain). */
export function planComposite(
  intent: CompositeIntent, ctx: CompositePlanCtx,
): CompositePlan {
  const issues = [...intent.issues];
  const explain: string[] = [];
  const steps: CompositePlanStep[] = [];
  const recipe = intent.recipe;
  let sourceClipId: string | null = null;

  const empty = () => ({ ok: false, recipe, steps, targetClipId: null,
    sourceClipId: null, explain, issues });
  if (!recipe) return empty();
  if (ctx.locked && recipe !== "reset_composition") {
    issues.push("the layer's composite properties are locked — " +
      "unlock them in the Compositing workspace before mutating");
    return empty();
  }

  /* matte-source resolution — the hint resolves against the live
   * candidate list; the default is the layer directly below. */
  const needsSource = recipe in MATTE_RECIPE_MODE;
  if (needsSource) {
    const hint = intent.overrides.sourceHint;
    if (hint === "below") sourceClipId = ctx.belowId;
    else if (hint === "above") sourceClipId = ctx.aboveId;
    else if (hint) {
      const hit = ctx.candidates.find((c) =>
        c.id === hint || c.id.endsWith(hint)
        || c.label.toLowerCase().includes(hint));
      if (hit) sourceClipId = hit.id;
      else {
        issues.push(`matte source '${hint}' doesn't match a clip on ` +
          "this timeline — sources are other visual layers");
        return empty();
      }
    }
    if (!sourceClipId) {
      sourceClipId = ctx.belowId ?? ctx.candidates[0]?.id ?? null;
      if (sourceClipId) {
        explain.push(
          "matte source defaults to the layer directly below — the " +
          "canonical stacking order makes it the natural source");
      }
    }
    if (!sourceClipId) {
      issues.push("no matte-source clip on this timeline — a track " +
        "matte samples another visual layer's evaluated frame");
      return empty();
    }
  }

  const setPayload = (fields: Record<string, unknown>) => ({
    timeline_id: ctx.timelineId, clip_id: ctx.clipId,
    ...fields, ...ctx.pin });
  const matteCmdPayload = (mode: CompositeMatteMode) => ({
    timeline_id: ctx.timelineId, clip_id: ctx.clipId,
    mode, source_clip_id: sourceClipId, ...ctx.pin });

  /* a create-layer step when the recipe's first governed command
   * isn't itself `composite.set` — composite.matte/ops require an
   * existing layer. */
  const ensureLayer = (): void => {
    if (!ctx.hasLayer) {
      steps.push({ label: "create composite layer",
        command: "timeline.composite.set",
        payload: setPayload({}) });
    }
  };

  const blendMode = BLEND_RECIPE_MODE[recipe];
  const matteMode = MATTE_RECIPE_MODE[recipe];

  if (recipe === "reset_composition") {
    if (!ctx.hasLayer) {
      issues.push("no composite layer to reset — the clip is already "
        + "in the neutral state");
      return empty();
    }
    steps.push({ label: "reset composite layer",
      command: "timeline.composite.reset",
      payload: setPayload({}) });
    explain.push("the layer row is removed — the clip returns to the "
      + "inert neutral render path");
    return { ok: true, recipe, steps, targetClipId: ctx.clipId,
      sourceClipId: null, explain, issues };
  }

  if (blendMode) {
    steps.push({
      label: ctx.hasLayer
        ? `blend mode → ${blendMode}`
        : `create layer with ${blendMode} blend`,
      command: "timeline.composite.set",
      payload: setPayload({ blend_mode: blendMode }) });
    explain.push(
      blendMode === "screen"
        ? "screen lightens by the inverse product — bright content "
          + "adds light, black contributes nothing"
        : blendMode === "add"
          ? "additive compositing sums channels — glows and light "
            + "wraps accumulate"
          : "multiply darkens by the product — the layer reads as a "
            + "shadow over what's below");
  }

  if (recipe === "foreground_over_background") {
    ensureLayer();
    steps.push({
      label: "open the Compositing workspace — stacking order is "
        + "the foreground/background authority",
      command: null, navTab: "compositing" });
    explain.push(
      "stacking order is the canonical authority — the top layer in "
      + "the list composites over what's below; raise/lower the "
      + "layer in the Compositing workspace to reorder");
  }

  if (recipe === "tracked_overlay") {
    ensureLayer();
    steps.push({ label: "author the tracking in the Tracking "
      + "workspace (position follows the tracked target)",
      command: null, navTab: "tracking",
      explain: ["tracked overlay = composite layer + tracking-driven "
        + "position; the tracking authority lives in the Tracking "
        + "workspace — composite keeps the layer composited over "
        + "what's below"] });
  }

  if (recipe === "camera_framed") {
    ensureLayer();
    steps.push({ label: "frame the composition with the camera "
      + "regions (post-composite authority)",
      command: null, navTab: "tracking",
      explain: ["the camera evaluates AFTER compositing — blend "
        + "and matte work happens in canvas space first, then the "
        + "camera frames the composed result"] });
  }

  if (matteMode) {
    ensureLayer();
    const modeLabel = matteMode === "alpha" ? "alpha matte"
      : matteMode === "alpha_inv" ? "inverted alpha matte"
      : matteMode === "luma" ? "luma matte" : "luma matte";
    steps.push({
      label: `bind ${modeLabel} → ${
        ctx.candidates.find((c) => c.id === sourceClipId)?.label
          ?? sourceClipId!.slice(-6)}`,
      command: "timeline.composite.matte",
      payload: matteCmdPayload(matteMode) });
    if (recipe === "subject_isolation") {
      explain.push(
        "subject isolation binds an alpha matte — the source layer " +
        "supplies the subject shape; authoring that matte content " +
        "(mask/track work) belongs to the Tracking workspace");
    }
    if (recipe === "animated_reveal") {
      steps.push({
        label: "opacity ramp — reveal animates 0 → 100% over ~1 s",
        command: "timeline.anim.batch",
        payload: {
          timeline_id: ctx.timelineId,
          operations: [
            { op: "anim.set", clip_id: ctx.clipId,
              param: "opacity", frame: 0, value: 0 },
            { op: "anim.set", clip_id: ctx.clipId,
              param: "opacity", frame: ctx.rampFrames, value: 1 },
          ],
          ...ctx.pin },
        explain: ["the reveal animates the layer's opacity over its "
          + "first ~1 s — edit the keys in the Animation workspace"] });
    }
  }

  if (!steps.length) {
    issues.push("nothing to change — the layer already satisfies "
      + "the requested composition");
    return empty();
  }
  return { ok: true, recipe, steps, targetClipId: ctx.clipId,
    sourceClipId, explain, issues };
}
