/** AVEP-1-I5 — bounded supported-intent interpreter.
 *
 * Deterministic, rule-based parsing of the documented override grammar.
 * It NEVER invents an interpretation: recognized spans are consumed
 * verbatim, conflicting or unsupported instructions produce explicit
 * issues (clarification requests), and leftover meaningful words are
 * reported rather than silently ignored. A parsed prompt is input to
 * planRecipe — never approval. */

import { INTERP_MODES, type InterpMode } from "../anim/animEval";
import type { Overrides, RecipeId } from "./recipes";

export interface ParsedIntent {
  recipe: RecipeId | null;
  overrides: Overrides;
  /** what was understood, in plain words. */
  understood: string[];
  /** unsupported / conflicting / ambiguous instructions. */
  issues: string[];
}

const RECIPE_WORDS: Array<[RegExp, RecipeId, string]> = [
  [/\bfade[ -]?in\b|\bfades? in\b/i, "fade_in", "fade in"],
  [/\bfade[ -]?out\b|\bfades? out\b/i, "fade_out", "fade out"],
  [/\bzoom[ -]?in\b|\bzooms? in\b|\bgrow\b/i, "zoom_in", "zoom in"],
  [/\bzoom[ -]?out\b|\bzooms? out\b|\bshrink\b/i, "zoom_out", "zoom out"],
  [/\bslide[ -]?in\b|\bslides? in\b/i, "slide_in", "slide in"],
  [/\b(?:subtle\s+|gentle\s+)?rotat(?:e|ion|ing)\b|\btilt\b/i,
    "rotate_subtle", "subtle rotation"],
];

const STOPWORDS = new Set([
  "a", "an", "the", "it", "to", "of", "in", "on", "at", "my", "me",
  "do", "make", "use", "with", "for", "over", "last", "please", "and",
  "this", "that", "clip", "clips", "animation", "anim", "keyframe",
  "keyframes", "key", "keys", "add", "apply", "want", "like", "would",
  "from", "by", "into", "onto", "across", "about", "around",
  "approximately", "roughly", "some", "more", "less", "bit", "little",
  "just", "can", "could", "should", "i", "give", "set", "put", "its",
  "then", "them", "is", "be", "existing", "your", "you", "we", "let",
  "frame", "frames", "second", "seconds", "sec", "secs",
]);

/** Parse `text` against the supported grammar. `fps` converts second
 * durations to frames. */
export function parseIntent(text: string, fps: number): ParsedIntent {
  const understood: string[] = [];
  const issues: string[] = [];
  const overrides: Overrides = {};
  let recipe: RecipeId | null = null;
  const consumed: Array<[number, number]> = [];

  const eat = (m: RegExpMatchArray | null): boolean => {
    if (m && m.index !== undefined) {
      consumed.push([m.index, m.index + m[0].length]);
      return true;
    }
    return false;
  };

  /* recipe — one recipe per prompt; a second = ambiguous. */
  for (const [re, id, label] of RECIPE_WORDS) {
    const m = text.match(re);
    if (!m) continue;
    if (recipe && recipe !== id) {
      issues.push(`mentions both '${label}' and another action — ` +
        "say one recipe at a time (fade in/out · zoom in/out · " +
        "slide in · subtle rotation)");
      continue;
    }
    if (recipe === id) continue;
    recipe = id;
    understood.push(`recipe: ${label}`);
    eat(m);
  }
  /* bare direction-free recipe words are ambiguous — say so. */
  if (!recipe) {
    if (/\bfades?\b/i.test(text)) {
      issues.push("'fade' alone is ambiguous — say 'fade in' or " +
        "'fade out'");
    } else if (/\bzooms?\b/i.test(text)) {
      issues.push("'zoom' alone is ambiguous — say 'zoom in' or " +
        "'zoom out'");
    }
  }

  /* negative quantities are never reinterpreted as positive. */
  const neg = text.match(
    /-\s*\d+(?:\.\d+)?\s*(?:s|sec|secs|second|seconds|f|fr|frame|frames|%|percent|pct|px|pixels?|°|deg(?:rees?)?)/i);
  if (neg) {
    issues.push(`negative value '${neg[0].trim()}' is not supported ` +
      "— direction comes from 'from the left/right/up/down'");
    consumed.push([neg.index!, neg.index! + neg[0].length]);
  }
  /** A match whose span was already consumed is ignored — parsing a
   * span twice must never reinterpret its meaning. */
  const free = (m: RegExpMatchArray | null) =>
    (m && !consumed.some(([a, b]) =>
      m.index! < b && m.index! + m[0].length > a) ? m : null);

  /* duration — seconds or frames; one value. */
  const durSec = free(text.match(
    /(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds)\b/i));
  const durF = free(text.match(/(\d+)\s*(f|fr|frame|frames)\b/i));
  if (durSec && durF) {
    issues.push(`two durations given (${durSec[0]}, ${durF[0]}) — ` +
      "say one, in seconds or frames");
  } else if (durSec) {
    const s = Number(durSec[1]);
    const f = Math.round(s * fps);
    if (!Number.isFinite(s) || s <= 0 || f < 1) {
      issues.push(`duration '${durSec[0]}' is not usable — it must ` +
        "be longer than 0");
    } else {
      overrides.durationFrames = f;
      understood.push(`duration ${s}s ≈ ${f}f`);
    }
    eat(durSec);
  } else if (durF) {
    const f = Number(durF[1]);
    if (f < 1) {
      issues.push(`duration '${durF[0]}' is not usable — it must ` +
        "be at least 1 frame");
    } else {
      overrides.durationFrames = f;
      understood.push(`duration ${f}f`);
    }
    eat(durF);
  }

  /* magnitude — %, px, or degrees; the recipe decides which applies. */
  const pct = free(text.match(/(\d+(?:\.\d+)?)\s*(?:%|percent\b|pct\b)/i));
  const px = free(text.match(/(\d+(?:\.\d+)?)\s*(px|pixel|pixels)\b/i));
  const deg = free(text.match(/(\d+(?:\.\d+)?)\s*(°|deg(?:rees?)?)/i));
  const magnitudes = [pct, px, deg].filter(Boolean);
  if (magnitudes.length > 1) {
    issues.push(`several magnitudes given (${magnitudes
      .map((m) => m![0]).join(", ")}) — say one`);
  }
  if (pct && magnitudes.length === 1) {
    overrides.magnitude = Number(pct[1]);
    understood.push(`magnitude ${pct[1]}%`);
    eat(pct);
  } else if (px && magnitudes.length === 1) {
    overrides.magnitude = Number(px[1]);
    understood.push(`offset ${px[1]}px`);
    eat(px);
  } else if (deg && magnitudes.length === 1) {
    overrides.magnitude = Number(deg[1]);
    understood.push(`magnitude ${deg[1]}°`);
    eat(deg);
  }

  /* direction — slide placement. */
  const dir = text.match(
    /from the (left|right|top|bottom)\b|\b(left|right|up|down)wards?\b/i);
  if (dir) {
    const d = (dir[1] ?? dir[2]).toLowerCase();
    const mapped = d === "up" ? "up" : d === "down" ? "down" : d;
    overrides.direction = mapped as Overrides["direction"];
    understood.push(`direction: from the ${mapped}`);
    eat(dir);
  }

  /* interpolation. */
  const interpM = text.match(
    /\b(linear)\b|\b(hold|stepped?)\b|\b(bezier)\b|\b(ease[-_ ]?in[-_ ]?out|eased?|smooth(?:ly)?)\b/i);
  if (interpM) {
    const w = (interpM[1] ?? interpM[2] ?? interpM[3] ?? interpM[4])
      .toLowerCase().replace(/[-_ ]/g, "");
    const it: InterpMode = w === "linear" ? "linear"
      : w === "hold" || w === "step" || w === "stepped" ? "hold"
      : w === "bezier" ? "bezier"
      : "ease_in_out";
    if (!INTERP_MODES.includes(it)) {
      issues.push(`interpolation '${interpM[0]}' is not supported`);
    } else {
      overrides.interp = it;
      understood.push(`interpolation: ${it.replace(/_/g, " ")}`);
    }
    eat(interpM);
  }

  /* placement — whole / start / end. */
  const place = text.match(
    /\b(whole|entire|full) (clip|animation)\b|\bat the (start|beginning)\b|\bfirst half\b|\bat the end\b|\blast (second|half|part)\b|\bfinal (second|part)\b/i);
  if (place) {
    const w = place[0].toLowerCase();
    overrides.placement = /start|beginning|first/.test(w) ? "start"
      : /end|last|final/.test(w) ? "end" : "whole";
    understood.push(`placement: ${overrides.placement}`);
    eat(place);
  }

  /* displacement authorization — explicit only. */
  const rep = text.match(
    /\breplac(?:e|ing)(?:\s+(?:the\s+)?exist(?:ing|ing\s+))?(?:keys?|keyframes?)?\b/i);
  if (rep) {
    overrides.replace = true;
    understood.push("authorized displacing existing keys");
    eat(rep);
  }

  /* leftover meaningful words — reported, never silently dropped. */
  const masked = text.split("").map((c, i) =>
    consumed.some(([a, b]) => i >= a && i < b) ? " " : c).join("");
  const leftovers = masked.toLowerCase().match(/[a-z]+/g)
    ?.filter((w) => w.length >= 4 && !STOPWORDS.has(w)) ?? [];
  // Recognized recipe/keyword roots that consume wider spans.
  const KNOWN = new Set([
    "fade", "fades", "zoom", "zooms", "slide", "slides", "rotat",
    "rotate", "rotation", "tilt", "grow", "shrink", "linear", "hold",
    "step", "stepped", "ease", "eased", "eases", "smooth", "smoothly",
    "bezier",
    "left", "right", "top", "bottom", "upwards", "downwards", "upward",
    "downward", "replace", "replacing", "displace", "whole", "entire",
    "full", "start", "beginning", "first", "half", "part", "final",
    "interpolate", "interpolation", "interp", "percent", "pixel",
    "pixels", "degree", "degrees", "unit", "units", "opacity", "value",
    "duration", "long", "over", "make", "zooming", "sliding", "fading",
  ]);
  const unknown = leftovers.filter((w) => !KNOWN.has(w));
  if (unknown.length) {
    issues.push(`didn't understand: ${unknown
      .map((w) => `'${w}'`).join(", ")} — supported wording: a recipe ` +
      "(fade/zoom/slide/rotate), a duration (3s / 12f), a magnitude " +
      "(10% / 5° / 160px), a direction (from the left…), an " +
      "interpolation (linear/hold/ease/bezier), or 'replace existing keys'");
  }

  if (!recipe && !issues.length &&
      Object.keys(overrides).length === 0) {
    issues.push("no supported instruction found — try 'fade in', " +
      "'zoom in 10%', 'slide in from the right', 'rotate 5 degrees', " +
      "optionally with 'over 2 seconds' or 'use linear'");
  }
  if (!recipe && !issues.length) {
    issues.push("overrides understood but no recipe — say which " +
      "action: fade in/out, zoom in/out, slide in, or subtle rotation");
  }
  return { recipe, overrides, understood, issues };
}
