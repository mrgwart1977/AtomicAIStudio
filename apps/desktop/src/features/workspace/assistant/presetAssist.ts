/** AVEP-2-I4 — contextual preset integration for the existing local
 * deterministic assistant (package H).
 *
 * Two pieces, both rule-based and honest:
 *  1. recommendPresets — context-consuming suggestions: which library
 *     presets apply to the ACTUAL clip (its channels, keys, extent,
 *     export posture), each with reasons and strong defaults.
 *  2. parsePresetIntent — a bounded grammar for preset requests:
 *     preset selection by name/category, duration ("over two
 *     seconds"), declared-parameter overrides ("increase scale by
 *     15%"), direction ("reverse"), preservation ("preserve existing
 *     rotation" → exclude), displacement ("replace existing keys")
 *     and placement ("at frame 12").
 *
 * Nothing executes: a parsed request resolves to pinned
 * anim.preset_apply ops that stage through the SAME preview →
 * approval → commit bridge as manual controls. */

import type {
  AnimPreset, TimelineClip, TimelineDetail,
} from "../../../api/types";
import { PARAM_NAMES } from "../anim/animBridge";
import { opPresetApply, type AnimOp } from "../anim/animBridge";

/** Prompts that address the preset library route here first — the
 * same pattern the graph grammar uses (GRAPH_TRIGGER). The explicit
 * word "preset" always routes here; preset-only names that share no
 * recipe word (push-in, pull-back, reveal, bounce, settle, entrance,
 * smooth-exit, cinematic) route here too. Bare recipe words like
 * "fade in"/"zoom in"/"slide in" keep routing to the existing recipe
 * grammar — presets never hijack established wording. */
export const PRESET_TRIGGER =
  /\b(presets?|push[ -]?in|pull[ -]?back|cinematic|rotation[ -]?reveal|scale[ -]?reveal|reveal|bounce|settle|entrance|smooth[ -]?exit)\b/i;

export interface PresetCtx {
  clip: TimelineClip;
  detail: Pick<TimelineDetail, "fps_num" | "fps_den">;
  /** clip-local extent in frames (float). */
  extent: number;
  clipLocal: number;
}

export interface PresetRecommendation {
  preset: AnimPreset;
  reasons: string[];
  /** suggested overrides relative to declared defaults. */
  suggested: { duration: number; atFrame: number };
}

/** Contextual picks — consumes real clip state. Ranked: a clip with
 * no opacity keys gets entrances first; a clip whose channels already
 * animate gets disclosures, not silence. */
export function recommendPresets(
  ctx: PresetCtx, library: AnimPreset[], limit = 4,
): PresetRecommendation[] {
  const extent = Math.max(1, Math.round(ctx.extent));
  const chans = ctx.clip.animation?.channels ?? [];
  const keyed = new Set(
    chans.filter((c) => c.enabled && c.keys.length).map((c) => c.param));
  const scored: { p: AnimPreset; score: number;
                  reasons: string[] }[] = [];
  for (const p of library) {
    const reasons: string[] = [];
    let score = 0;
    const params = p.template.channels.map((c) => c.param);
    const overlap = params.filter((x) => keyed.has(x));
    const fresh = params.filter((x) => !keyed.has(x));
    if (fresh.length) {
      score += 2;
      reasons.push(`creates ${fresh.join(", ")} — no existing ` +
        `${fresh.length === 1 ? "channel" : "channels"} on this clip`);
    }
    if (overlap.length) {
      reasons.push(`${overlap.join(", ")} already animate(s) — ` +
        "collisions refuse unless you replace; preview discloses");
    }
    const dur = p.template.duration.frames;
    if (dur <= extent) {
      score += 2;
      reasons.push(`fits the clip (${dur}f of ~${extent}f)`);
    } else {
      reasons.push(`template ${dur}f exceeds the clip's ~${extent}f ` +
        "— the duration override clamps it");
    }
    if (p.scope === "builtin") score += 1;
    if (p.favorite) { score += 3; reasons.push("favorite"); }
    if (p.template.channels.some((c) => c.keys.some(
      (k) => k.interp === "bezier"))) {
      reasons.push("advanced-curve variant — rendered by the " +
        "evaluated-frame export path");
    }
    if (keyed.size === 0 &&
        ["fade-in", "smooth-entrance", "slide-in-left"]
          .some((s) => p.id.endsWith(s))) {
      score += 2;
      reasons.push("clean first animation for an unanimated clip");
    }
    scored.push({ p, score, reasons });
  }
  scored.sort((a, b) =>
    b.score - a.score || a.p.name.localeCompare(b.p.name));
  return scored.slice(0, limit).map(({ p, reasons }) => ({
    preset: p,
    reasons,
    suggested: {
      duration: Math.min(p.template.duration.frames,
        Math.max(1, Math.round(extent))),
      atFrame: Math.max(0, Math.round(ctx.clipLocal)),
    },
  }));
}

/* ── bounded intent grammar ─────────────────────────────────────── */

export interface ParsedPresetIntent {
  preset: AnimPreset | null;
  overrides: {
    duration?: number; intensity?: number;
    direction?: "forward" | "reverse";
    params?: Record<string, number>;
    excludeParams?: string[];
    atFrame?: number; replace?: boolean;
    rounding?: "round";
  };
  understood: string[];
  issues: string[];
}

const PRESET_WORDS: Array<[RegExp, string]> = [
  [/cinematic[ -]?push[ -]?in|push[ -]?in/i, "cinematic-push-in"],
  [/cinematic[ -]?pull[ -]?back|pull[ -]?back/i, "cinematic-pull-back"],
  [/rotation[ -]?reveal|rotation reveal/i, "rotation-reveal"],
  [/scale[ -]?reveal|scale reveal/i, "scale-reveal"],
  [/slide[ -]?and[ -]?settle|slide and settle/i, "slide-and-settle"],
  [/subtle[ -]?bounce|bounce/i, "subtle-bounce"],
  [/smooth[ -]?entrance|entrance/i, "smooth-entrance"],
  [/smooth[ -]?exit|exit/i, "smooth-exit"],
  [/slide[ -]?in[ -]?left|slide in from the left/i, "slide-in-left"],
  [/slide[ -]?in[ -]?right|slide in from the right/i, "slide-in-right"],
  [/slide[ -]?out[ -]?left|slide out.*left/i, "slide-out-left"],
  [/slide[ -]?out[ -]?right|slide out.*right/i, "slide-out-right"],
  [/fade[ -]?in\b|fades? in\b/i, "fade-in"],
  [/fade[ -]?out\b|fades? out\b/i, "fade-out"],
  [/slide[ -]?in\b/i, "slide-in-left"],
  [/zoom[ -]?in\b/i, "scale-reveal"],
];

/** Parse a preset-addressed prompt against the live library. User
 * presets are matched by (normalized) name; built-ins by slug words. */
export function parsePresetIntent(
  text: string, library: AnimPreset[],
  ctx: { fps: number; extent: number; clipLocal: number },
): ParsedPresetIntent {
  const understood: string[] = [];
  const issues: string[] = [];
  const overrides: ParsedPresetIntent["overrides"] = {};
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

  /* preset selection — slug words first, then user-library names. */
  let preset: AnimPreset | null = null;
  const matches: AnimPreset[] = [];
  for (const [re, slug] of PRESET_WORDS) {
    const m = text.match(re);
    if (!m) continue;
    const hit = library.find((p) => p.id === `builtin.${slug}`);
    if (hit && !matches.includes(hit)) {
      matches.push(hit);
      eat(m);
    }
  }
  const low = text.toLowerCase();
  for (const p of library) {
    if (p.scope === "builtin") continue;
    const name = p.name.toLowerCase();
    if (name.length >= 3 && low.includes(name) && !matches.includes(p)) {
      matches.push(p);
    }
  }
  if (matches.length > 1) {
    issues.push(`mentions ${matches.map((m) => `'${m.name}'`)
      .join(" and ")} — apply one preset at a time`);
  } else if (matches.length === 1) {
    preset = matches[0];
    understood.push(`preset: ${preset.name}`);
  }

  /* duration — seconds or frames; digits or small number words
   * ("over two seconds", "ten frames"). */
  const NUMWORDS: Record<string, number> = {
    a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5,
    six: 6, seven: 7, eight: 8, nine: 9, ten: 10, half: 0.5 };
  const NUM = "(\\d+(?:\\.\\d+)?|\\b(?:an|one|two|three|four|five|" +
    "six|seven|eight|nine|ten|half|a)\\b)";
  const num = (s: string) => NUMWORDS[s.toLowerCase()] ?? Number(s);
  const durSec = free(text.match(
    new RegExp(NUM + "\\s*(s|sec|secs|second|seconds)\\b", "i")));
  const durF = free(text.match(
    new RegExp(NUM + "\\s*(f|fr|frame|frames)\\b", "i")));
  if (durSec && durF) {
    issues.push(`two durations given (${durSec[0]}, ${durF[0]}) — ` +
      "say one, in seconds or frames");
  } else if (durSec) {
    const s = num(durSec[1]);
    const f = Math.round(s * ctx.fps);
    if (!Number.isFinite(s) || s <= 0 || f < 1) {
      issues.push(`duration '${durSec[0]}' is not usable`);
    } else {
      overrides.duration = f;
      understood.push(`duration ${s}s ≈ ${f}f`);
    }
    eat(durSec);
  } else if (durF) {
    const f = num(durF[1]);
    if (f < 1) {
      issues.push(`duration '${durF[0]}' is not usable`);
    } else {
      overrides.duration = f;
      understood.push(`duration ${f}f`);
    }
    eat(durF);
  }

  /* direction — reverse / backward. */
  const dir = text.match(/\brevers(?:e|ed|al)\b|\bbackward(?:s)?\b/i);
  if (dir) {
    overrides.direction = "reverse";
    understood.push("direction: reverse (qualified I3 semantics — " +
      "hold segments refuse)");
    eat(dir);
  }

  /* intensity — "increase scale by N%" binds a declared scale-ish
   * parameter when the preset declares one; a bare "by N%" is the
   * intensity factor otherwise. */
  const inc = free(text.match(
    /increas(?:e|ing)\s+([a-z_]+)\s+by\s+(\d+(?:\.\d+)?)\s*%/i));
  const dec = free(text.match(
    /decreas(?:e|ing)\s+([a-z_]+)\s+by\s+(\d+(?:\.\d+)?)\s*%/i));
  const inten = free(text.match(
    /intensity\s+(?:of\s+|to\s+|at\s+)?(\d+(?:\.\d+)?)\s*%/i));
  for (const m of [inc, dec].filter(Boolean)) {
    const word = (m![1]).toLowerCase();
    const pct = Number(m![2]);
    const candidates = (preset?.template.params ?? []).filter((p) =>
      p.name.toLowerCase().includes(word));
    if (!candidates.length) {
      issues.push(`'${m![0].trim()}' — preset ` +
        (preset ? `'${preset.name}' declares no '${word}' parameter`
                : "has no matching declared parameter"));
      continue;
    }
    const spec = candidates[0];
    const sign = m === inc ? 1 : -1;
    const value = spec.default === 0 ? sign * pct / 100
      : spec.default * (1 + sign * pct / 100);
    overrides.params = { ...(overrides.params ?? {}),
      [spec.name]: Math.round(value * 1e6) / 1e6 };
    understood.push(`${spec.name} = ${overrides.params[spec.name]} ` +
      `(${m === inc ? "+" : "−"}${pct}% of default ${spec.default})`);
    eat(m);
  }
  if (inten) {
    const f = Number(inten[1]) / 100;
    if (!(f > 0 && f <= 4)) {
      issues.push(`intensity '${inten[0]}' is outside (0%, 400%]`);
    } else {
      overrides.intensity = Math.round(f * 1e6) / 1e6;
      understood.push(`intensity ${inten[1]}%`);
    }
    eat(inten);
  }

  /* preservation — "preserve/keep/leave existing <param words>" →
   * exclude those template channels. */
  const keep = free(text.match(
    /(?:preserve|keep|leave|don't touch|do not touch)\s+(?:the\s+)?(?:existing\s+)?([a-z_ ]+)/i));
  if (keep) {
    const words = keep[1].toLowerCase().replace(/_/g, " ");
    const hit = PARAM_NAMES.filter((p) =>
      words.includes(p.replace(/_/g, " ")) ||
      words.includes(p.split("_")[0]));
    if (hit.length) {
      overrides.excludeParams = hit;
      understood.push(`preserve existing: ${hit.join(", ")} ` +
        "(those template channels are excluded)");
    } else {
      issues.push(`'${keep[0].trim()}' — no preset channel matches; ` +
        `supported params: ${PARAM_NAMES.join(", ")}`);
    }
    eat(keep);
  }

  /* placement — "at frame N" / "at N". */
  const at = free(text.match(/\bat\s+(?:frame\s+)?(\d+)\b/i));
  if (at) {
    overrides.atFrame = Number(at[1]);
    understood.push(`placement at clip-local frame ${at[1]}`);
    eat(at);
  }

  /* displacement — explicit only. */
  const rep = text.match(
    /\breplac(?:e|ing)(?:\s+(?:the\s+)?exist(?:ing|ing\s+))?(?:keys?|keyframes?)?\b/i);
  if (rep) {
    overrides.replace = true;
    understood.push("authorized displacing existing keys");
    eat(rep);
  }

  /* rounding — "round to the nearest frame" opt-in. */
  const rnd = text.match(/\bround(?:ing)?\b/i);
  if (rnd) {
    overrides.rounding = "round";
    understood.push("nearest-frame placement adopted (disclosed)");
    eat(rnd);
  }

  if (!preset && !issues.length) {
    issues.push("no preset matched — say a preset name (" +
      library.slice(0, 6).map((p) => p.name).join(", ") + ", …)");
  }
  return { preset, overrides, understood, issues };
}

/** Resolve a parsed request into pinned ops (one per clip — the
 * bounded multi-clip surface shares one atomic batch). */
export function planPresetApply(
  preset: AnimPreset, clips: TimelineClip[],
  ctx: PresetCtx, ov: ParsedPresetIntent["overrides"],
): { ok: boolean; ops: AnimOp[]; explain: string[]; issues: string[] } {
  const explain: string[] = [];
  const issues: string[] = [];
  const dur = ov.duration ?? preset.template.duration.frames;
  const atFrame = ov.atFrame ?? Math.max(0, Math.round(ctx.clipLocal));
  if (dur < 1) issues.push("duration must be at least 1 frame");
  for (const p of preset.template.params) {
    const v = ov.params?.[p.name];
    if (v === undefined) continue;
    if (p.minimum !== undefined && v < p.minimum) {
      issues.push(`${p.name} = ${v} below its minimum ${p.minimum}`);
    }
    if (p.maximum !== undefined && v > p.maximum) {
      issues.push(`${p.name} = ${v} above its maximum ${p.maximum}`);
    }
  }
  explain.push(`${preset.name} r${preset.revision} (${preset.scope}) ` +
    `· ${dur}f @ clip-local ${atFrame}` +
    (ov.direction === "reverse" ? " · reversed" : "") +
    (ov.intensity !== undefined && ov.intensity !== 1
      ? ` · intensity ${ov.intensity}` : ""));
  if (preset.template.channels.some((c) => c.keys.some(
    (k) => k.interp === "bezier"))) {
    explain.push("contains advanced curves — rendered by the " +
      "evaluated-frame export path");
  }
  if (ov.excludeParams?.length) {
    explain.push(`preserving existing ${ov.excludeParams.join(", ")} ` +
      "— those template channels are excluded");
  }
  if (issues.length) return { ok: false, ops: [], explain, issues };
  const ops = clips.map((c) => opPresetApply(c.id, {
    presetId: preset.id, atFrame, duration: dur,
    ...(ov.intensity !== undefined ? { intensity: ov.intensity } : {}),
    ...(ov.direction ? { direction: ov.direction } : {}),
    ...(ov.rounding ? { rounding: ov.rounding } : {}),
    ...(ov.replace ? { replace: true } : {}),
    ...(ov.params ? { params: ov.params } : {}),
    ...(ov.excludeParams?.length
      ? { excludeParams: ov.excludeParams } : {}),
    presetRevision: preset.revision }));
  return { ok: true, ops, explain, issues };
}
