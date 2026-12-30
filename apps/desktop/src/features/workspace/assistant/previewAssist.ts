/** AVEP-P4 — bounded preview intent → governed preview commands.
 *
 * Same rule as every assistant grammar: deterministic parsing only,
 * recognized spans consumed verbatim, contradictions/ambiguity become
 * explicit issues, leftover meaningful words are reported. The output
 * is ONE governed command — `timeline.preview.render` or
 * `timeline.preview.clear` — which previews + commits through the
 * command envelope only on explicit approval. No external AI, no
 * free-form reasoning claims.
 *
 * Supported intent (documented grammar):
 *   action    "render preview" | "render the preview" |
 *             "preview this part" | "clear rendered preview" |
 *             "clear preview cache" | "drop preview segments"
 *   quality   fast | 540p → p540 · balanced | 720p → p720 (default) ·
 *             high | 1080p → p1080
 *   interval  "from frame A to frame B" | "frames A–B" |
 *             "next N frames|seconds" | "around the playhead" |
 *             "whole timeline"
 *   mode      "preview mode automatic|original|proxy|rendered" |
 *             "switch/set preview to …" | "use/prefer proxies" |
 *             "automatic preview" (P-5 — the unified hybrid mode;
 *             applied as a presentation preference, never a
 *             timeline mutation)
 *   explain   "preview coverage" | "why is the preview
 *             red/unavailable" | "what source is the preview
 *             using" | "why is playback buffering" | "explain cache
 *             or resource limits" (P-5/P-6 — an honest explanation
 *             of the decided source/prepared state; no command)
 *   prepare   "prepare the next 30 seconds" | "prepare the selected
 *             scene" | "prioritize my editing area" | "prepare
 *             upcoming playback" (P-6 — resolves to the same bounded
 *             governed render request; 'prioritize my editing area'
 *             resolves to the playhead interval)
 *   cancel    "cancel preview preparation" | "cancel obsolete
 *             preview preparation" (P-6 — cancels outstanding
 *             automatic preparation jobs the coordinator issued;
 *             manual renders are untouched; a presentation-level
 *             action, no governed command)
 */

export const PREVIEW_TRIGGER =
  /\b(?:render(?:ed)?|clear|drop|regenerate|re-?render|prepare|cancel|prioriti[sz]e)s?\s+(?:the\s+|my\s+|upcoming\s+)?(?:rendered\s+)?(?:preview|preparation|playback)|preview\s+(?:segment|cache|render|mode|coverage|quality|preparation)|rendered\s+preview|(?:use|prefer)\s+proxies|automatic\s+preview|proxy\s+preview|(?:switch|set|change)\s+(?:the\s+)?preview\s+(?:to\s+)?(?:auto|automatic|original|proxy|proxies|rendered|cinematic)|why\s+is\s+(?:the\s+)?(?:preview|playback)|what\s+source|obsolete\s+preview|editing\s+area|preview\s+cache|resource\s+limits?|prepares?\s+(?:the\s+)?(?:next|selected|upcoming|current|following)|use\s+(?:a\s+)?(?:fast|balanced|high(?:-?quality)?|540p|720p|1080p)\s+preview|explain\s+why\b|why\s+playback\s+is\s+buffer/i;

/** Mirror of the backend previewsegment/v1 MAX_SEGMENT_FRAMES bound —
 * the grammar plans inside admission so a valid plan can never 422 on
 * length. */
export const PREVIEW_MAX_SEGMENT_FRAMES = 512;

export type HybridMode = "auto" | "original" | "proxy" | "rendered";

export interface PreviewIntent {
  action: "render" | "clear" | "coverage" | "cancel" | null;
  startFrame: number | null;
  endFrame: number | null;
  profile: "p540" | "p720" | "p1080" | null;
  /** P-5 — the unified hybrid mode when the prompt selects one. */
  mode: HybridMode | null;
  /** 'playhead' | 'range' | 'whole' — how the interval resolved. */
  intervalKind: "playhead" | "range" | "whole" | null;
  understood: string[];
  issues: string[];
}

const STOPWORDS = new Set([
  "a", "an", "the", "it", "to", "of", "in", "on", "at", "my", "me",
  "do", "make", "use", "with", "for", "over", "please", "and", "this",
  "that", "can", "could", "should", "i", "give", "your", "you", "we",
  "let", "then", "is", "be", "out", "up", "so", "just", "some",
  "from", "by", "into", "around", "about", "now", "too", "also",
]);

const KNOWN = new Set([
  "render", "rendered", "rendering", "regenerate", "rerender",
  "preview", "previews", "segment", "segments", "cache", "clear",
  "cleared", "drop", "dropped", "quality", "fast", "balanced",
  "high", "frame", "frames", "second", "seconds", "sec", "secs",
  "playhead", "timeline", "whole", "entire", "next", "part",
  "interval", "range", "cover", "covers", "default",
  "auto", "automatic", "original", "originals", "proxy", "proxies",
  "cinematic", "mode", "switch", "change", "prefer", "coverage",
  "source", "unavailable", "red", "why", "what", "using",
  // P-6 — sustained preparation vocabulary.
  "prepare", "preparing", "preparation", "cancel", "cancelled",
  "prioritize", "prioritise", "buffer", "buffering", "upcoming",
  "editing", "area", "obsolete", "smooth", "sequence", "selected",
  "scene", "shot", "limit", "limits", "limitation", "limitations",
  "resource", "resources", "current", "playback", "explain",
  "affected",
]);

export function parsePreviewIntent(
  text: string, ctx: { playheadFrame: number; programEnd: number;
                       fps: number },
): PreviewIntent {
  const understood: string[] = [];
  const issues: string[] = [];
  const consumed: Array<[number, number]> = [];
  const out: PreviewIntent = {
    action: null, startFrame: null, endFrame: null, profile: null,
    mode: null, intervalKind: null, understood, issues,
  };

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

  /* P-5 — unified hybrid mode selection FIRST (more specific than
   * the action verbs): 'preview mode X', 'switch/set/change preview
   * to X', 'use/prefer proxies', 'automatic/cinematic preview'. The
   * mode is a presentation preference — the panel applies it to the
   * store directly (no governed command: nothing mutates). */
  const modeWords: Array<[RegExp, HybridMode, string]> = [
    [/\bauto(?:matic)?\b/, "auto", "Automatic — recommended"],
    [/\boriginals?\b/, "original", "Original"],
    [/\bproxies\b|\bproxy\b/, "proxy", "Proxy preferred"],
    [/\brendered\b|\bcinematic\b/, "rendered", "Rendered"],
  ];
  const modeCtx = text.match(
    /\bpreview\s+mode\s+(?:to\s+)?(\w+)|(?:switch|set|change)\s+(?:the\s+)?preview\s+(?:to\s+)?(\w+)|(?:use|prefer)s?\s+(proxies)|(?:auto(?:matic)?|proxy|rendered|cinematic)\s+preview\b/i);
  if (modeCtx) {
    const word = (modeCtx[1] ?? modeCtx[2] ?? modeCtx[3]
      ?? modeCtx[0]).toLowerCase();
    let picked: HybridMode | null = null;
    let label = "";
    for (const [re, id, l] of modeWords) {
      if (re.test(word)) { picked = id; label = l; break; }
    }
    if (!picked) {
      issues.push(`'${word}' is not a preview mode — say `
        + "automatic, original, proxy or rendered");
    } else {
      out.mode = picked;
      understood.push(`preview mode: ${label}`);
    }
    eat(modeCtx);
  }
  /* Contradiction: a mode selection AND another mode word elsewhere
   * in the prompt. */
  if (out.mode) {
    const maskedNow = text.split("").map((c, i) =>
      consumed.some(([a, b]) => i >= a && i < b) ? " " : c).join("");
    for (const [re, , l] of modeWords) {
      const m2 = maskedNow.match(re);
      if (m2) {
        issues.push(`conflicting mode words ('${m2[0]}' — ${l}) — `
          + "say one of automatic, original, proxy or rendered");
        break;
      }
    }
  }

  /* P-5/P-6 — coverage/preparation explanation: 'preview coverage',
   * 'why is the preview red/unavailable', 'what source is the
   * preview using', 'why is playback buffering', 'explain cache or
   * resource limits' — an honest answer, never a command. */
  const covM = free(text.match(
    /\bpreview\s+coverage\b|\bwhy\s+is\s+(?:the\s+)?preview\b|\bwhy\s+is\s+(?:the\s+)?playback\s+buffer|\bwhy\s+playback\s+is\s+buffer|buffering\b|what\s+source\b|\bcache\s+(?:or\s+)?resource|resource\s+limits?\b|\bexplain\s+(?:the\s+)?(?:cache|resource|why)/i));
  if (covM) {
    out.action = "coverage";
    understood.push("action: explain preview coverage/source");
    eat(covM);
  }

  /* P-6 — cancel outstanding preparation: 'cancel preview
   * preparation', 'cancel obsolete preview preparation'. A
   * presentation-level action — only requests this coordinator
   * issued are cancelled; manual renders are untouched. */
  const cancelM = free(text.match(
    /\bcancels?\b[^.]*?\b(?:preview|preparation|prefetch|render)/i));
  /* action — one per prompt; render and clear together = ambiguous.
   * `free` keeps a 'rendered' inside an eaten mode span from
   * double-firing as the render action. */
  const clearM = free(text.match(
    /\b(?:clear|drop|delete|remove)s?\b[^.]*?\bpreview|preview\s+(?:cache|segments?)\b/i));
  const renderM = free(text.match(
    /\b(?:re-?)?render(?:ed|ing)?s?\b|\bregenerates?\b|\bpre-?renders?\b|\bprepares?\b|\bprioriti[sz]es?\b|\buse\s+(?:a\s+)?(?:fast|balanced|high(?:-?quality)?|540p|720p|1080p)\s+preview\b/i));
  if (cancelM && (renderM || clearM)) {
    issues.push("mentions both preparing/rendering and cancelling "
      + "— say one preview action at a time");
    return out;
  }
  if (clearM && renderM) {
    issues.push("mentions both rendering and clearing — say one "
      + "preview action at a time");
    return out;
  }
  if (cancelM) {
    out.action = "cancel";
    understood.push("action: cancel outstanding preview "
      + "preparation");
    eat(cancelM);
  } else if (clearM) {
    out.action = "clear";
    understood.push("action: clear rendered preview cache");
    eat(clearM);
  } else if (renderM) {
    out.action = "render";
    understood.push("action: render preview segment");
    eat(renderM);
  }

  /* quality — one per prompt; conflicting qualities = ambiguous. */
  const qualities: Array<[RegExp, PreviewIntent["profile"], string]> = [
    [/\bfast\b|\b540p\b|\blow(?:er|est)?\s+quality\b/i, "p540",
      "Fast — 540p"],
    [/\bbalanced\b|\b720p\b|\bmedium\s+quality\b|\bdefault\b/i, "p720",
      "Balanced — 720p"],
    [/\bhigh\b|\b1080p\b|\bbest\s+quality\b|\bfull\s+quality\b/i,
      "p1080", "High — 1080p"],
  ];
  for (const [re, id, label] of qualities) {
    const m = text.match(re);
    if (!m) continue;
    if (out.profile && out.profile !== id) {
      issues.push(`conflicting qualities — say one of fast/540p, `
        + "balanced/720p or high/1080p");
      continue;
    }
    if (out.profile === id) continue;
    out.profile = id;
    understood.push(`quality: ${label}`);
    eat(m);
  }

  /* interval — explicit range, bounded span, playhead, or whole. */
  const rangeM = free(text.match(
    /(?:from\s+)?frames?\s+(\d+)\s*(?:to|-|–)\s*(\d+)\b/i));
  const fromToM = free(text.match(
    /\bfrom\s+frame\s+(\d+)\s+to\s+frame\s+(\d+)\b/i));
  const nextF = free(text.match(
    /\bnext\s+(\d+)\s*(f|fr|frame|frames)\b/i));
  const nextS = free(text.match(
    /\bnext\s+(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds)\b/i));
  const wholeM = free(text.match(
    /\b(?:the\s+)?(?:whole|entire|full)\s+(?:timeline|preview)\b/i));
  const playheadM = free(text.match(
    /\b(?:around|at|from)\s+(?:the\s+)?playhead\b|\bthis\s+(?:part|sequence|shot|scene)\b|\b(?:my|current)\s+editing\s+area\b|\bselected\s+(?:scene|shot|sequence)\b|\bupcoming\s+playback\b/i));

  const intervals = [rangeM ?? fromToM, nextF ?? nextS, wholeM,
    playheadM].filter(Boolean);
  if (intervals.length > 1) {
    issues.push("several intervals given — say one range, a bounded "
      + "span, 'around the playhead', or 'whole timeline'");
  } else if (rangeM || fromToM) {
    const m = (rangeM ?? fromToM)!;
    const a = Number(m[1]), b = Number(m[2]);
    if (!(a >= 0 && b > a)) {
      issues.push(`range '${m[0]}' is not usable — the end must `
        + "exceed the start");
    } else {
      out.startFrame = a; out.endFrame = b;
      out.intervalKind = "range";
      understood.push(`interval: frames ${a}–${b}`);
    }
    eat(m);
  } else if (nextF || nextS) {
    const m = (nextF ?? nextS)!;
    const n = Number(m[1]);
    const frames = m[2].toLowerCase().startsWith("s")
      ? Math.round(n * ctx.fps) : n;
    if (!Number.isFinite(frames) || frames < 1) {
      issues.push(`span '${m[0]}' is not usable — it must be at `
        + "least 1 frame");
    } else {
      out.startFrame = ctx.playheadFrame;
      out.endFrame = ctx.playheadFrame + frames;
      out.intervalKind = "playhead";
      understood.push(`interval: next ${frames}f from the playhead`);
    }
    eat(m);
  } else if (wholeM) {
    out.startFrame = 0; out.endFrame = ctx.programEnd;
    out.intervalKind = "whole";
    understood.push("interval: whole timeline");
    eat(wholeM);
  } else if (playheadM) {
    out.startFrame = ctx.playheadFrame;
    out.endFrame = ctx.playheadFrame; // caller applies the bound
    out.intervalKind = "playhead";
    understood.push("interval: around the playhead");
    eat(playheadM);
  }

  /* leftover meaningful words — reported, never silently dropped. */
  const masked = text.split("").map((c, i) =>
    consumed.some(([a, b]) => i >= a && i < b) ? " " : c).join("");
  const leftovers = masked.toLowerCase().match(/[a-z]+/g)
    ?.filter((w) => w.length >= 4 && !STOPWORDS.has(w)
      && !KNOWN.has(w) && !/^\d+p$/.test(w)) ?? [];
  if (leftovers.length) {
    issues.push(`didn't understand: ${leftovers
      .map((w) => `'${w}'`).join(", ")} — supported wording: `
      + "'render preview', 'clear preview cache', a quality "
      + "(fast/balanced/high or 540p/720p/1080p) and an interval "
      + "('from frame A to frame B', 'next 2 seconds', 'around the "
      + "playhead', 'whole timeline')");
  }

  if (!out.action && !out.mode && !issues.length) {
    issues.push("no supported preview action found — try 'render "
      + "preview', 'render preview high quality', 'render the next "
      + "2 seconds', or 'clear preview cache'");
  }
  return out;
}

export interface PreviewPlan {
  ok: boolean;
  command: "timeline.preview.render" | "timeline.preview.clear" | null;
  startFrame: number | null;
  endFrame: number | null;
  profile: string | null;
  /** P-5 — the unified hybrid mode to apply via the store when the
   * prompt selected one (a presentation preference — applied
   * immediately on approval, not a governed command). */
  mode: HybridMode | null;
  /** P-5 — 'coverage' asks for an honest explanation of the decided
   * source at the playhead — the panel computes it from the live
   * coverage map; no command, nothing to approve. */
  coverage: boolean;
  /** P-6 — 'cancel' asks the panel to invoke the coordinator's
   * bounded preparation cancellation (governed job-cancel per issued
   * request; manual renders untouched). Presentation-level — no
   * governed command, still an explicit Apply. */
  cancelPreparation: boolean;
  label: string;
  explain: string[];
  issues: string[];
}

/** Plan the single governed command — the bounded interval applies
 * the backend's MAX_SEGMENT_FRAMES bound (512) so the request can
 * never exceed admission; a 'whole timeline' intent splits into the
 * visible window the playhead sits in and the user iterates (a whole-
 * timeline render is several requests — labeled honestly, not
 * silently truncated). */
export function planPreview(
  intent: PreviewIntent,
  ctx: { playheadFrame: number; programEnd: number;
         maxSegmentFrames: number },
): PreviewPlan {
  const issues = [...intent.issues];
  const explain: string[] = [];
  const base = { startFrame: null, endFrame: null, profile: null,
    mode: intent.mode, coverage: false, cancelPreparation: false };
  if (!intent.action && !intent.mode) {
    return { ...base, ok: false, command: null,
      label: "", explain, issues };
  }
  if (intent.action === "cancel") {
    return { ...base, ok: issues.length === 0, command: null,
      cancelPreparation: true,
      label: "Cancel outstanding preview preparation",
      explain: ["cancels every in-flight automatic preparation job "
        + "the coordinator issued (bounded governed job-cancel) — "
        + "manual renders, verified coverage and the timeline are "
        + "untouched"], issues };
  }
  if (intent.action === "coverage") {
    return { ...base, ok: issues.length === 0, command: null,
      coverage: true,
      label: "Explain which preview source serves the playhead "
        + "and why",
      explain: ["reads the canonical coverage map — names the "
        + "decided source (original/proxy/rendered/unavailable) "
        + "and the reason; nothing changes"], issues };
  }
  if (intent.mode) {
    explain.push(`preview mode → ${intent.mode} (applied to the `
      + "shared preview selection — not a timeline change)");
  }
  if (intent.action === "clear") {
    return { ...base, ok: true, command: "timeline.preview.clear",
      label: "Clear rendered preview segments for this timeline",
      explain: [...explain,
        "removes every segment row + unreferenced blobs — "
        + "derived media only; originals and the timeline are "
        + "untouched"], issues };
  }
  if (!intent.action) {
    /* Mode-only prompt — presentation preference, no command. */
    return { ...base, ok: issues.length === 0, command: null,
      label: `Set preview mode to ${intent.mode}`, explain,
      issues };
  }
  const bound = ctx.maxSegmentFrames;
  let start = intent.startFrame ?? ctx.playheadFrame;
  let end = intent.endFrame ?? start + bound;
  if (intent.intervalKind === "playhead"
      && intent.endFrame === intent.startFrame) {
    end = start + bound;
  }
  if (end - start > bound) {
    explain.push(`the interval exceeds the ${bound}-frame bound — `
      + `rendering frames ${start}–${start + bound}; request the `
      + "rest in another pass");
    end = start + bound;
  }
  if (ctx.programEnd > 0 && end > ctx.programEnd) {
    end = ctx.programEnd;
    explain.push(`the interval was clipped to the program end `
      + `(${ctx.programEnd} frames)`);
  }
  if (!(end > start)) {
    issues.push("no renderable interval remains after bounding — "
      + "the playhead sits at the program end");
    return { ...base, ok: false, command: null,
      label: "", explain, issues };
  }
  const profile = intent.profile ?? "p720";
  if (!intent.profile) {
    explain.push("no quality specified — Balanced 720p (the "
      + "recommended default) applies");
  }
  return {
    ...base, ok: issues.length === 0,
    command: "timeline.preview.render",
    startFrame: start, endFrame: end, profile,
    label: `Render preview frames ${start}–${end} at ${profile}`,
    explain, issues,
  };
}
