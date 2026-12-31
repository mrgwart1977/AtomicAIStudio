/** AVEP-4-I3 (L) — bounded tracking-camera intent → typed governed plan.
 *
 * Same rule as every assistant grammar: deterministic parsing only,
 * recognized spans consumed verbatim, contradictions/ambiguity become
 * explicit issues, leftover meaningful words are reported. The output
 * is an ORDERED plan of governed commands — each step previews and
 * commits through the trackcamera bridge only on explicit approval.
 * A binding binds 1:1 to a camera; when the target camera already
 * owns a binding no create step is needed — the ops step reconfigures
 * it. The create step's binding id resolves AFTER it commits (steps
 * execute strictly in order). No external AI.
 *
 * Required recipe families (documented grammar):
 *   follow      follow the (selected|tracked|named) subject
 *   center      center the subject
 *   thirds      keep the subject on the left|right third
 *   smooth      smooth cinematic follow | stronger smoothing
 *   group       frame the group | all subjects | both subjects
 *   zoom        adaptive zoom | limit zoom to N×
 *   conservative  conservative tracking (confidence + smoothing)
 *   hold        hold position if the subject is lost
 *   authored    keep the authored camera if the subject is lost
 *   reacquire   smooth reacquisition (over N frames)
 *   override    preserve manual corrections | apply explicit correction
 *
 * Bounded prompt overrides:
 *   target      track 'NAME' | the selected track | both subjects
 *   weight      weight N | prioritize (the) first target
 *   composition a preset (center|left-third|right-third|upper-third|
 *               lower-third|group|safe) | on the left|right third |
 *               headroom N | lead room N | safe margins N M
 *   motion      tau N(s) | dead zone N | damping N | max speed N |
 *               max accel N | x only | y only
 *   zoom        limit zoom to N | adaptive zoom
 *   policy      confidence N | hold on loss | fall back to authored |
 *               refuse when lost | reacquire over N frames
 *   override    preserve my manual camera keyframes | override dx N dy N
 *   window      from frame N | to frame N
 *   state       (and) enable it | enabled
 *
 * 'preserve my manual camera keyframes' sets the override family with
 * contribution enabled — authored channels are never touched by the
 * binding (the contract composes on them, never overwrites).
 */

import type { TrackCameraOp } from "../anim/trackCameraBridge";

/* tracking-camera vocabulary only triggers on explicit intent —
 * 'track' alone belongs to the track grammar; 'follow' to the
 * follow grammar (claimed earlier in the panel). */
export const TRACKCAM_TRIGGER =
  /\btracking[- ]?camera\b|\btrack[- ]?cam\b|\btracked (?:camera|shot)\b|\bfollow (?:the |this |that |my |your |her |him |them |each |every |both )?(?:selected |tracked |named )?(?:subject|character|person|face|actor)\b|\bkeep (?:the |this |that |her |him |them )?(?:selected |tracked )?(?:subject|character|actor|face) in (?:the )?frame\b|\bframe (?:the |this |both |all |each |every )?(?:selected |tracked |named )?(?:subject|character|group|subjects)\b|\bcenter (?:the |this |that )?(?:selected |tracked )?(?:subject|character)\b|\bcamera (?:follow|pursue|track|chase)\b/i;

export interface TrackCamOverrides {
  recipe: string | null;
  trackName?: string;
  allSubjects?: boolean;
  preset?: string;
  anchorUv?: [number, number];
  anchorLabel?: string;
  headroom?: number;
  leadRoom?: number;
  leadDirection?: "left" | "right" | "up" | "down";
  safeMargins?: [number, number];
  tauSeconds?: number;
  deadZone?: [number, number];
  damping?: number;
  maxSpeed?: number;
  maxAccel?: number;
  axes?: "both" | "x" | "y";
  adaptiveZoom?: boolean;
  maxZoom?: number;
  confidenceMin?: number;
  lossPolicy?: "hold_last" | "authored" | "refuse";
  reacquireFrames?: number;
  weight?: number;
  prioritizeFirst?: boolean;
  required?: boolean;
  preserveManual?: boolean;
  overrideDelta?: [number, number];
  windowFrom?: number;
  windowTo?: number;
  enable?: boolean;
  cameraName?: string;
}

export interface TrackCamIntent {
  overrides: TrackCamOverrides;
  understood: string[];
  issues: string[];
}

const STOPWORDS = new Set([
  "a", "an", "the", "it", "to", "of", "in", "on", "at", "my", "me",
  "do", "make", "use", "with", "for", "over", "last", "please", "and",
  "this", "that", "shot", "shots", "camera", "cameras", "create",
  "add", "apply", "want", "like", "would", "from", "by", "into",
  "onto", "across", "about", "around", "some", "just", "can", "could",
  "should", "i", "give", "set", "put", "its", "then", "them", "is",
  "be", "your", "you", "we", "let", "frame", "frames", "second",
  "seconds", "sec", "secs", "have", "has", "as", "new", "named",
  "called", "one", "two", "three", "when", "while", "keep", "keeps",
  "her", "him", "his", "their", "they", "each", "every", "current",
]);

export function parseTrackCamIntent(text: string): TrackCamIntent {
  const understood: string[] = [];
  const issues: string[] = [];
  const overrides: TrackCamOverrides = { recipe: null };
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

  /* ── the trigger matches but is consumed LATE — family and detail
   *    words glued to it (e.g. 'smooth camera follow', 'frame the
   *    group', 'center the subject') must still be visible to their
   *    parsers. The trigger-derived recipe is DEFERRED: it assigns
   *    only when no specific family matched, and a generic 'follow'
   *    trigger never conflicts with a named family. ── */
  const trig = text.match(TRACKCAM_TRIGGER);
  let trigRecipe: { id: string; label: string } | null = null;
  if (trig) {
    const t = trig[0].toLowerCase();
    if (/\bcenter/.test(t))
      trigRecipe = { id: "center", label: "center the subject" };
    else if (/\bframe\b/.test(t)
             && /\b(?:group|subjects|both|all)\b/.test(t))
      trigRecipe = { id: "group", label: "frame the group" };
    else if (/\bkeep\b/.test(t))
      trigRecipe = { id: "follow", label: "keep the subject in frame" };
    else trigRecipe = { id: "follow", label: "follow the subject" };
  }

  /* ── value-bearing family phrases — parsed BEFORE the recipe
   *    words so 'reacquire over 12 frames' / 'explicit correction
   *    dx N dy M' aren't split apart by the bare recipe match. Each
   *    also implies its recipe family when nothing else claimed it. */
  const req = free(text.match(
    /\bre-?acqui(?:sition|re)\s*(?:over|in|within)?\s*(\d+)\s*(?:f|fr|frames?)\b|\bre-?acquire over (\d+)\b/i));
  if (req) {
    const v = Number(req[1] ?? req[2]);
    if (v < 1) {
      issues.push(`reacquisition '${req[1] ?? req[2]}' — ≥ 1 frame`);
    } else {
      overrides.reacquireFrames = v;
      understood.push(`reacquire over ${v} frames`);
      if (!overrides.recipe) {
        overrides.recipe = "reacquire";
        understood.push("recipe: smooth reacquisition");
      }
    }
    eat(req);
  }
  const pm = free(text.match(
    /\bpreserve (?:my |the )?(?:manual )?(?:camera )?(?:key-?frames?|corrections?|work)\b|\bkeep (?:my |the )?(?:manual )?(?:camera )?(?:key-?frames?|corrections?)\b|\bmanual override preservation\b/i));
  if (pm) {
    overrides.preserveManual = true;
    understood.push("preserve manual camera corrections");
    if (!overrides.recipe) {
      overrides.recipe = "override";
      understood.push("recipe: preserve manual corrections");
    }
    eat(pm);
  }
  const od = free(text.match(
    /\b(?:apply )?(?:explicit )?(?:camera )?correction\s*(?:dx|by|of)?\s*(-?\d+(?:\.\d+)?)\s*(?:dy|,|x|and|by)\s*(-?\d+(?:\.\d+)?)\b|\boverride\s*dx\s*(-?\d+(?:\.\d+)?)\s*dy\s*(-?\d+(?:\.\d+)?)\b/i));
  if (od) {
    overrides.overrideDelta = [Number(od[1] ?? od[3]),
                               Number(od[2] ?? od[4])];
    understood.push(`explicit correction (${overrides.overrideDelta[0]},` +
      ` ${overrides.overrideDelta[1]})`);
    if (!overrides.recipe) {
      overrides.recipe = "override";
      understood.push("recipe: explicit correction");
    }
    eat(od);
  }

  /* ── recipe family — first coherent match wins; a second
   *    conflicting family is an issue, never a silent merge. ── */
  const setRecipe = (id: string, label: string,
                     m: RegExpMatchArray | null) => {
    if (!m) return;
    if (overrides.recipe && overrides.recipe !== id) {
      issues.push(`mentions both '${overrides.recipe}' and ` +
        `'${id}' — one tracking-camera recipe at a time`);
      eat(m);
      return;
    }
    if (!overrides.recipe) {
      overrides.recipe = id;
      understood.push(`recipe: ${label}`);
    }
    eat(m);
  };
  setRecipe("smooth", "smooth cinematic follow",
    free(text.match(/\bsmooth(?:ly|er|ing)? (?:cinematic )?(?:camera )?(?:follow|movement|move|motion)\b|\bsmoother (?:camera )?(?:movement|follow|motion)\b|\bstronger smoothing\b/i)));
  setRecipe("conservative", "conservative tracking",
    free(text.match(/\bconservative (?:subject )?(?:track(?:ing)?|follow(?:ing)?|pursuit)\b|\bconservatively\b/i)));
  setRecipe("reacquire", "smooth reacquisition",
    free(text.match(/\bsmooth(?:ly)? (?:re-?)?acqui(?:sition|re|ring)\b|\bre-?acqui(?:sition|re|ring)\b/i)));
  setRecipe("override", "preserve manual corrections",
    free(text.match(/\bmanual (?:camera )?overrides?\b|\bexplicit (?:camera )?correction\b/i)));

  /* ── target identity / selection ────────────────────────────── */
  const namedT = free(text.match(
    /track ['"]([^'"]+)['"]|subject ['"]([^'"]+)['"]|target ['"]([^'"]+)['"]|character ['"]([^'"]+)['"]/i));
  if (namedT) {
    overrides.trackName =
      namedT[1] ?? namedT[2] ?? namedT[3] ?? namedT[4];
    understood.push(`target: track '${overrides.trackName}'`);
    eat(namedT);
  }
  const allSub = free(text.match(
    /\b(?:the |both |all |each |every )?(?:two |three )?(?:selected |tracked )?(?:subjects|characters|targets)\b|\bgroup\b/i));
  if (allSub && /\b(?:both|all|group|subjects|characters|targets)\b/i.test(allSub[0])) {
    overrides.allSubjects = true;
    understood.push("targets: the selected tracks (group framing)");
    if (!overrides.recipe) {
      overrides.recipe = "group";
      understood.push("recipe: frame the group");
      if (!overrides.preset) overrides.preset = "group_center";
    }
    eat(allSub);
  }
  const selSub = free(text.match(
    /\b(?:the |this |that |my |her |him )?selected\b|\bthe subject\b|\bthe character\b|\bthe tracked (?:subject|face|target)\b/i));
  if (selSub && !overrides.trackName && !overrides.allSubjects) {
    understood.push("target: the selected track");
    eat(selSub);
  }

  /* ── deferred trigger recipe — assigns when no specific family
   *    claimed the recipe; a generic 'follow' trigger never
   *    conflicts with a named family. THEN the trigger span is
   *    finally consumed. ── */
  if (trigRecipe) {
    if (!overrides.recipe) {
      overrides.recipe = trigRecipe.id;
      understood.push(`recipe: ${trigRecipe.label}`);
      /* the recipe family carries its composition preset — the
       * trigger span is consumed below, before the preset words
       * parse, so the derivation lives here. */
      if (trigRecipe.id === "center" && !overrides.preset)
        overrides.preset = "center";
      if (trigRecipe.id === "group") {
        overrides.allSubjects = true;
        if (!overrides.preset) overrides.preset = "group_center";
      }
    } else if (trigRecipe.id !== "follow"
               && overrides.recipe !== trigRecipe.id) {
      issues.push(`mentions both '${overrides.recipe}' and ` +
        `'${trigRecipe.id}' — one tracking-camera recipe at a time`);
    }
    eat(trig);
  }

  /* ── composition preset + framing ───────────────────────────── */
  /* backend COMPOSITION_PRESETS: center|left_third|right_third|
   * upper_third|lower_third|custom|group_center|safe — the anchor
   * words below give the side-specific thirds their own grammar. */
  const presetWords: Array<[RegExp, string, string]> = [
    [/\bcenter(?:ed|ing)?\b|\bcentred\b|\bin (?:the )?(?:middle|center)\b/i,
      "center", "centered"],
    [/\bgroup[- ]?(?:center|framing|shot)\b/i,
      "group_center", "group center"],
    [/\bupper[- ]?third\b|\btop[- ]?third\b/i,
      "upper_third", "upper third"],
    [/\blower[- ]?third\b|\bbottom[- ]?third\b/i,
      "lower_third", "lower third"],
    [/\bsafe (?:composition|framing|preset)\b/i, "safe", "safe"],
  ];
  for (const [re, id, label] of presetWords) {
    const m = free(text.match(re));
    if (!m) continue;
    if (overrides.preset && overrides.preset !== id) {
      issues.push(`mentions both '${label}' and another composition ` +
        "preset — say one");
      eat(m);
      continue;
    }
    if (!overrides.preset) {
      overrides.preset = id;
      understood.push(`composition: ${label}`);
    }
    eat(m);
  }
  const thirdL = free(text.match(
    /\b(?:on |at |to )?the left[- ]?third\b|\bleft[- ]?third\b/i));
  const thirdR = free(text.match(
    /\b(?:on |at |to )?the right[- ]?third\b|\bright[- ]?third\b/i));
  if (thirdL && thirdR) {
    issues.push("both left-third and right-third framing — say one");
    eat(thirdL); eat(thirdR);
  } else if (thirdL) {
    overrides.anchorUv = [1 / 3, 0.5];
    overrides.anchorLabel = "left third";
    understood.push("frame the subject on the left third");
    eat(thirdL);
  } else if (thirdR) {
    overrides.anchorUv = [2 / 3, 0.5];
    overrides.anchorLabel = "right third";
    understood.push("frame the subject on the right third");
    eat(thirdR);
  }

  /* ── headroom / lead room / safe margins ────────────────────── */
  const hr = free(text.match(
    /\bhead[ -]?room\s*(?:of|by|=|at)?\s*(\d+(?:\.\d+)?)\s*(%|percent|pct)?\b/i));
  if (hr) {
    const v = Number(hr[1]);
    const f = hr[2] ? v / 100 : v;
    if (f <= 0 || f > 0.9) {
      issues.push(`headroom '${hr[1]}' is not usable — 0 < f < 0.9`);
    } else {
      overrides.headroom = f;
      understood.push(`headroom ${hr[2] ? `${v}%` : f}`);
    }
    eat(hr);
  }
  const lr = free(text.match(
    /\blead[ -]?room\s*(?:of|by|=|at)?\s*(\d+(?:\.\d+)?)\s*(%|percent|pct)?\b|\blead[- ]?room\b/i));
  if (lr) {
    if (lr[1] !== undefined) {
      const v = Number(lr[1]);
      const f = lr[2] ? v / 100 : v;
      if (f <= 0 || f > 0.9) {
        issues.push(`lead room '${lr[1]}' is not usable — ` +
          "0 < f < 0.9");
      } else {
        overrides.leadRoom = f;
        understood.push(`lead room ${lr[2] ? `${v}%` : f}`);
      }
    } else {
      understood.push("lead room (default fraction)");
      overrides.leadRoom = 0.2;
    }
    const dir = free(text.match(
      /\blead(?:ing)? (?:to )?the (left|right|top|bottom|up|down)\b|\blead (?:the )?(left|right|up|down)\b/i));
    if (dir) {
      const d = (dir[1] ?? dir[2]).toLowerCase();
      overrides.leadDirection =
        (d === "top" ? "up" : d === "bottom" ? "down" : d) as
          TrackCamOverrides["leadDirection"];
      understood.push(`lead toward the ${overrides.leadDirection}`);
      eat(dir);
    }
    eat(lr);
  }
  const sm = free(text.match(
    /\bsafe[ -]?margins?\s*(?:of|by|=|at)?\s*(\d+(?:\.\d+)?)\s*(?:%|percent|pct)?\s*(?:x|by|,|and)?\s*(\d+(?:\.\d+)?)?\s*(?:%|percent|pct)?\b/i));
  if (sm) {
    const x = Number(sm[1]);
    const fx = sm[1] !== undefined && sm[0].match(/%|percent|pct/)
      ? x / 100 : x;
    const y = sm[2] !== undefined ? Number(sm[2]) : x;
    const fy = y;
    if (fx < 0 || fx > 0.49 || fy < 0 || fy > 0.49) {
      issues.push(`safe margins '${sm[0].trim()}' are not usable — ` +
        "each fraction < 0.49");
    } else {
      overrides.safeMargins = [fx, sm[2] !== undefined ? fy : fx];
      understood.push(
        `safe margins ${Math.round(overrides.safeMargins[0] * 1000) / 1000}` +
        ` / ${Math.round(overrides.safeMargins[1] * 1000) / 1000}`);
    }
    eat(sm);
  }

  /* ── smoothing / dead zone / damping / speed / accel / axes ── */
  const tau = free(text.match(
    /\btau\s*(?:=|of)?\s*(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?)?\b|\bsmoothing\s*(?:of|by|=|to)?\s*(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?)?\b/i));
  if (tau) {
    const v = Number(tau[1] ?? tau[2]);
    if (v <= 0) {
      issues.push(`tau '${tau[1] ?? tau[2]}' is not usable — must be > 0`);
    } else {
      overrides.tauSeconds = v;
      understood.push(`smoothing tau ${v}s`);
    }
    eat(tau);
  }
  const dz = free(text.match(
    /\bdead[ -]?zones?\s*(?:of|by|=|at)?\s*(\d+(?:\.\d+)?)\s*(?:x|by|,|and)?\s*(\d+(?:\.\d+)?)?\b/i));
  if (dz) {
    const w = Number(dz[1]);
    const h = dz[2] !== undefined ? Number(dz[2]) : w;
    if (w <= 0 || w > 1 || h <= 0 || h > 1) {
      issues.push(`dead zone '${dz[0].trim()}' is not usable — ` +
        "fractions 0–1");
    } else {
      overrides.deadZone = [w, h];
      understood.push(`dead zone ${w} × ${h}`);
    }
    eat(dz);
  }
  const damp = free(text.match(
    /\bdamping\s*(?:of|by|=|to)?\s*(\d+(?:\.\d+)?)\b/i));
  if (damp) {
    const v = Number(damp[1]);
    if (v < 0) {
      issues.push(`damping '${damp[1]}' is not usable — must be ≥ 0`);
    } else {
      overrides.damping = v;
      understood.push(`damping ${v}`);
    }
    eat(damp);
  }
  const spd = free(text.match(
    /\bmax(?:imum)? speed\s*(?:of|to|=)?\s*(\d+(?:\.\d+)?)\b|\bspeed limit\s*(?:of|to|=)?\s*(\d+(?:\.\d+)?)\b/i));
  if (spd) {
    const v = Number(spd[1] ?? spd[2]);
    if (v <= 0) {
      issues.push(`speed limit '${spd[1] ?? spd[2]}' — must be > 0`);
    } else {
      overrides.maxSpeed = v;
      understood.push(`max speed ${v} px/s`);
    }
    eat(spd);
  }
  const acc = free(text.match(
    /\bmax(?:imum)? accel(?:eration)?\s*(?:of|to|=)?\s*(\d+(?:\.\d+)?)\b|\bacceleration limit\s*(?:of|to|=)?\s*(\d+(?:\.\d+)?)\b/i));
  if (acc) {
    const v = Number(acc[1] ?? acc[2]);
    if (v <= 0) {
      issues.push(`accel limit '${acc[1] ?? acc[2]}' — must be > 0`);
    } else {
      overrides.maxAccel = v;
      understood.push(`max accel ${v} px/s²`);
    }
    eat(acc);
  }
  const xOnly = free(text.match(/\bx[- ]?only\b|\bhorizontal only\b/i));
  const yOnly = free(text.match(/\by[- ]?only\b|\bvertical only\b/i));
  const bothAx = free(text.match(/\bboth axes\b|\bx ?(?:and|&) ?y\b/i));
  if ([xOnly, yOnly, bothAx].filter(Boolean).length > 1) {
    issues.push("conflicting axis constraints — say x only, y only, " +
      "or both axes");
  } else if (xOnly) {
    overrides.axes = "x"; understood.push("axes: x only"); eat(xOnly);
  } else if (yOnly) {
    overrides.axes = "y"; understood.push("axes: y only"); eat(yOnly);
  } else if (bothAx) {
    overrides.axes = "both"; understood.push("axes: both"); eat(bothAx);
  }

  /* ── zoom bounds ────────────────────────────────────────────── */
  const az = free(text.match(/\badaptive[- ]?zoom\b|\bauto[- ]?zoom\b/i));
  if (az) {
    overrides.adaptiveZoom = true;
    understood.push("adaptive zoom");
    eat(az);
  }
  const zm = free(text.match(
    /\b(?:limit|cap|max(?:imum)?|up to)\s*(?:the )?zoom\s*(?:to|at|=|of)?\s*(\d+(?:\.\d+)?)\s*[x×]?\b|\bzoom\s*(?:to|at|=|of)\s*(\d+(?:\.\d+)?)\s*[x×]\b/i));
  if (zm) {
    const v = Number(zm[1] ?? zm[2]);
    if (v <= 0) {
      issues.push(`zoom limit '${zm[1] ?? zm[2]}' — must be > 0`);
    } else {
      overrides.maxZoom = v;
      overrides.adaptiveZoom = true;
      understood.push(`adaptive zoom capped at ${v}×`);
    }
    eat(zm);
  }
  const cz = free(text.match(
    /\bconservative zoom\b|\bmodest zoom\b/i));
  if (cz) {
    overrides.adaptiveZoom = true;
    overrides.maxZoom = Math.min(overrides.maxZoom ?? 1.4, 1.4);
    understood.push("conservative zoom (≤1.4×)");
    eat(cz);
  }

  /* ── confidence / loss policy / reacquisition ───────────────── */
  const conf = free(text.match(
    /\bconfidence\s*(?:of|≥|>=|at least|min(?:imum)?|threshold)?\s*(\d+(?:\.\d+)?)\b/i));
  if (conf) {
    const v = Number(conf[1]);
    if (v < 0 || v > 1) {
      issues.push(`confidence '${conf[1]}' — a fraction 0–1`);
    } else {
      overrides.confidenceMin = v;
      understood.push(`confidence threshold ${v}`);
    }
    eat(conf);
  }
  const holdLoss = free(text.match(
    /\bhold (?:on |the )?(?:tracking )?(?:loss|lost|position)\b|\bhold (?:the )?(?:last|current) (?:position|target)\b|\bkeep (?:the )?position (?:if|when) (?:the )?(?:subject|track|target) (?:is )?(?:lost|missing)\b|\bhold if .* (?:lost|missing)\b/i));
  const authoredLoss = free(text.match(
    /\b(?:keep|use|fall ?back (?:to|on)|return to) (?:the )?(?:current |my )?authored camera\b|\bfall ?back to (?:the )?authored\b|\bauthored (?:camera )?if (?:the )?(?:subject|track|target) (?:is )?(?:lost|missing)\b/i));
  const refuseLoss = free(text.match(
    /\brefuse (?:when|if|on) (?:the )?(?:subject|track|target)? ?(?:is )?(?:lost|missing|gone)\b|\bfail (?:when|if) (?:the )?(?:subject|track|target) (?:is )?(?:lost|missing)\b/i));
  const losses = [holdLoss, authoredLoss, refuseLoss].filter(Boolean);
  if (losses.length > 1) {
    issues.push("conflicting lost-target policies — say 'hold on " +
      "loss', 'fall back to authored' or 'refuse when lost'");
    losses.forEach(eat);
  } else if (holdLoss) {
    overrides.lossPolicy = "hold_last";
    understood.push("loss policy: hold the last resolved position");
    eat(holdLoss);
  } else if (authoredLoss) {
    overrides.lossPolicy = "authored";
    understood.push("loss policy: fall back to the authored camera");
    eat(authoredLoss);
  } else if (refuseLoss) {
    overrides.lossPolicy = "refuse";
    understood.push("loss policy: refuse when the subject is lost");
    eat(refuseLoss);
  }
  /* ── weight / priority / required ───────────────────────────── */
  const wt = free(text.match(
    /\bweight\s*(?:of|=|to)?\s*(\d+(?:\.\d+)?)\b/i));
  if (wt) {
    const v = Number(wt[1]);
    if (v <= 0) {
      issues.push(`weight '${wt[1]}' — must be > 0`);
    } else {
      overrides.weight = v;
      understood.push(`target weight ${v}`);
    }
    eat(wt);
  }
  const prio = free(text.match(
    /\bprioriti[sz]e (?:the )?(?:first|named|primary) (?:target|subject|track)\b|\bprimary (?:target|subject)\b/i));
  if (prio) {
    overrides.prioritizeFirst = true;
    understood.push("prioritize the primary target");
    eat(prio);
  }
  const opt = free(text.match(
    /\boptional (?:target|subject|track)\b|\bnon[- ]?required\b/i));
  if (opt) {
    overrides.required = false;
    understood.push("target is optional (dropped when unavailable)");
    eat(opt);
  }

  /* ── window / enable / camera target ────────────────────────── */
  const wf = free(text.match(
    /\bfrom frame\s*(\d+)\b|\bwindow (?:from|starts?) (?:frame )?(\d+)\b/i));
  const wt2 = free(text.match(
    /\bto frame\s*(\d+)\b|\bwindow (?:to|ends?) (?:frame )?(\d+)\b/i));
  if (wf) {
    overrides.windowFrom = Number(wf[1] ?? wf[2]);
    understood.push(`window from frame ${overrides.windowFrom}`);
    eat(wf);
  }
  if (wt2) {
    overrides.windowTo = Number(wt2[1] ?? wt2[2]);
    understood.push(`window to frame ${overrides.windowTo}`);
    eat(wt2);
  }
  const en = free(text.match(
    /\b(?:and )?enables?\b|\b(?:and )?enable it\b|\benabled\b|\bturn (?:it )?on\b/i));
  if (en) {
    overrides.enable = true;
    understood.push("enable the binding");
    eat(en);
  }
  const camN = free(text.match(
    /on (?:the )?camera ['"]([^'"]+)['"]|camera ['"]([^'"]+)['"]/i));
  if (camN) {
    overrides.cameraName = camN[1] ?? camN[2];
    understood.push(`on camera '${overrides.cameraName}'`);
    eat(camN);
  }

  /* leftover meaningful words — reported, never silently dropped. */
  const masked = text.split("").map((c, i) =>
    consumed.some(([a, b]) => i >= a && i < b) ? " " : c).join("");
  const leftovers = masked.toLowerCase().match(/[a-z-]+/g)
    ?.filter((w) => w.length >= 4 && !STOPWORDS.has(w)) ?? [];
  const KNOWN = new Set([
    "track", "tracked", "tracking", "tracks", "subject", "subjects",
    "character", "characters", "person", "face", "actor", "target",
    "targets", "follow", "follows", "followed", "following", "pursue",
    "chase", "camera", "cameras", "cam", "keep", "keeps", "frame",
    "frames", "framing", "group", "center", "centered", "centred",
    "middle", "third", "thirds", "left", "right", "top", "bottom",
    "upper", "lower", "edge", "edges", "clear", "headroom", "lead",
    "leading", "room", "leadroom", "safe", "margin", "margins",
    "smooth", "smoothly", "smoother", "smoothing", "cinematic",
    "movement", "motion", "move", "dead", "zone", "zones", "damping",
    "damp", "tau", "speed", "limit", "limits", "accel", "acceleration",
    "maximum", "adaptive", "auto", "zoom", "conservative",
    "conservatively", "modest", "confidence", "threshold", "minimum",
    "least", "hold", "holds", "holding", "position", "lost", "loss",
    "missing", "gone", "authored", "fallback", "return", "refuse",
    "refuses", "fail", "acquisition", "acquire", "acquiring",
    "reacquire", "reacquisition", "weight", "prioritize", "prioritise",
    "primary", "first", "optional", "required", "nonrequired",
    "preserve", "preserving", "preservation", "manual", "manually",
    "keyframe", "keyframes", "key", "keys", "correction", "corrections",
    "override", "overrides", "explicit", "window", "from", "enable",
    "enables", "enabled", "turn", "selected", "selected", "both",
    "all", "only", "horizontal", "vertical", "axes", "axis",
    "stronger", "apply", "applying", "applies",
  ]);
  const unknown = leftovers.filter((w) => !KNOWN.has(w));
  if (unknown.length) {
    issues.push(`didn't understand: ${unknown
      .map((w) => `'${w}'`).join(", ")} — supported wording: 'follow ` +
      "the subject', 'center the subject', 'keep her on the left " +
      "third', 'frame the group', 'smooth camera movement', " +
      "'adaptive zoom', 'limit zoom to 1.4x', 'conservative " +
      "tracking', 'hold on loss', 'fall back to authored', " +
      "'reacquire over N frames', 'preserve my manual keyframes', " +
      "a track ('track NAME'), weight, headroom, lead room, safe " +
      "margins, tau, dead zone, damping, speed/accel limits, " +
      "confidence, window frames, 'on camera NAME', 'and enable it'");
  }
  if (!overrides.recipe && !issues.length) {
    issues.push("no tracking-camera recipe found — supported " +
      "families: follow a subject, center, left/right third, " +
      "smooth follow, group framing, adaptive zoom, conservative " +
      "tracking, hold on loss, authored fallback, reacquisition, " +
      "manual correction");
  }
  return { overrides, understood, issues };
}

/* ── the typed plan ──────────────────────────────────────────────── */

export interface TrackCamPlanStep {
  /** governed command type (trackCameraBridge types). */
  command: string;
  /** human-readable summary for the approval card. */
  label: string;
}

export interface TrackCamPlan {
  ok: boolean;
  steps: TrackCamPlanStep[];
  /** staged tcam.* ops for the trackcamera.ops step. */
  ops: TrackCameraOp[];
  /** recipe family + per-target ops disambiguated at interpret. */
  targetTrackIds: string[];
  /** camera the binding targets (resolved at interpret time). */
  targetCameraId: string | null;
  /** scope: the timeline the plan was pinned to (null = unscoped). */
  timelineId: string | null;
  explain: string[];
  issues: string[];
}

/** Plan the governed binding steps for an intent. A binding binds
 * 1:1 to a camera — `boundCameraIds` decides create-vs-reconfigure.
 * Steps: [trackcamera.create?] → [trackcamera.ops]. */
export function planTrackCamera(
  intent: TrackCamIntent,
  ctx: {
    /** cameras the binding can target. */
    existingCameras: { id: string; name: string }[];
    /** camera ids that already own a binding row (1:1). */
    boundCameraIds: string[];
    /** camera resolved for the selected clip / selected in the
     * panel — the default binding target. */
    resolvedCameraId: string | null;
    /** project tracks eligible to target (interpret-time library). */
    tracks: { id: string; name: string; enabled: boolean;
              clip_id: string | null }[];
    /** the clip context — its tracks are the default targets. */
    clipId: string;
    /** the timeline the plan scopes to. */
    timelineId: string | null;
    /** clip-track association for the default target selection. */
    clipTrackIds: string[];
  },
): TrackCamPlan {
  const o = intent.overrides;
  const empty: TrackCamPlan = { ok: false, steps: [], ops: [],
    targetTrackIds: [], targetCameraId: null,
    timelineId: ctx.timelineId, explain: [],
    issues: [...intent.issues] };
  if (intent.issues.length) return empty;

  /* resolve the camera the binding targets */
  let camId: string | null = null;
  if (o.cameraName) {
    const row = ctx.existingCameras.find(
      (c) => c.name.toLowerCase() === o.cameraName!.toLowerCase());
    if (!row) {
      empty.issues.push(`no camera named '${o.cameraName}' exists — ` +
        "create it first, or target a different camera");
      return empty;
    }
    camId = row.id;
  } else {
    camId = ctx.resolvedCameraId;
    if (!camId) {
      empty.issues.push("no camera resolves for this clip and no " +
        "camera is selected — create/assign a camera first, or say " +
        "'on camera 'NAME''");
      return empty;
    }
  }

  /* resolve target tracks — a named track must exist; the default is
   * the clip's tracks; 'both/all subjects' targets every clip track. */
  let targets: { id: string; name: string }[] = [];
  if (o.trackName) {
    const t = ctx.tracks.find(
      (x) => x.name.toLowerCase() === o.trackName!.toLowerCase());
    if (!t) {
      empty.issues.push(`no track named '${o.trackName}' exists — ` +
        "targets are never fabricated; create/track it first");
      return empty;
    }
    targets = [t];
  } else {
    const clipTracks = ctx.tracks.filter(
      (t) => ctx.clipTrackIds.includes(t.id));
    if (!clipTracks.length) {
      empty.issues.push("no tracks on this clip to target — create " +
        "and populate a track first ('track the subject'), or name " +
        "one ('track 'NAME'')");
      return empty;
    }
    targets = o.allSubjects ? clipTracks : [clipTracks[0]];
  }

  const ops: TrackCameraOp[] = [];
  const explain: string[] = [];
  const steps: TrackCamPlanStep[] = [];
  const hasBinding = ctx.boundCameraIds.includes(camId);

  if (!hasBinding) {
    steps.push({ command: "trackcamera.create",
      label: "create a tracking-camera binding on this camera " +
        "(disabled)" });
    explain.push("Create a trackcamera/v1 row bound to the camera " +
      "— created disabled by convention");
  }

  /* targets — full declared target set replaces the committed list
   * so the result is exactly what was said. */
  const declared = targets.map((t, i) => ({
    track_id: t.id, weight: o.weight ?? 1.0,
    priority: o.prioritizeFirst && i === 0 ? 1 : 0,
    required: o.required ?? true }));
  ops.push({ op: "tcam.targets", targets: declared });
  explain.push(
    `Target${targets.length > 1 ? "s" : ""}: ` +
    targets.map((t) => `'${t.name || t.id.slice(-6)}'`).join(", ") +
    (o.allSubjects ? " (group framing)" : "") +
    (o.prioritizeFirst ? ", first target prioritized" : "") +
    (o.weight !== undefined ? ` at weight ${o.weight}` : "") +
    (o.required === false ? " (optional)" : ""));

  /* recipe families carry a composition preset: 'center' frames the
   * target at comp center, 'group' marks group-center intent. */
  const recipePreset = o.preset
    ?? (o.recipe === "center" ? "center"
        : o.recipe === "group" ? "group_center" : undefined);
  if (recipePreset) {
    ops.push({ op: "tcam.preset", preset: recipePreset });
    explain.push(`Composition preset: ${recipePreset.replace("_", "-")}`);
  }
  if (o.anchorUv) {
    ops.push({ op: "tcam.anchor",
               u: o.anchorUv[0], v: o.anchorUv[1] });
    explain.push(`Framing anchor: ${o.anchorLabel}`);
  }
  if (o.headroom !== undefined) {
    ops.push({ op: "tcam.headroom",
               mode: "fraction", fraction: o.headroom });
    explain.push(`Headroom ${o.headroom}`);
  }
  if (o.leadRoom !== undefined) {
    /* contract: mode 'authored' requires an explicit unit direction;
     * 'auto' leads along the qualified motion direction. */
    const dirVec: [number, number] | null =
      o.leadDirection === "left" ? [-1, 0]
      : o.leadDirection === "right" ? [1, 0]
      : o.leadDirection === "up" ? [0, -1]
      : o.leadDirection === "down" ? [0, 1] : null;
    ops.push({ op: "tcam.leadroom",
               mode: dirVec ? "authored" : "auto",
               fraction: o.leadRoom,
               ...(dirVec ? { direction: dirVec } : {}) });
    explain.push(`Lead room ${o.leadRoom}` +
      (o.leadDirection ? ` toward ${o.leadDirection}` : " (auto)"));
  }
  if (o.safeMargins) {
    ops.push({ op: "tcam.safe_margins",
               x: o.safeMargins[0], y: o.safeMargins[1] });
    explain.push(`Safe margins ${o.safeMargins[0]} / ` +
      `${o.safeMargins[1]}`);
  }
  if (o.tauSeconds !== undefined) {
    ops.push({ op: "tcam.smooth", tau_seconds: o.tauSeconds });
    explain.push(`Smoothing tau ${o.tauSeconds}s`);
  }
  if (o.recipe === "smooth" && o.tauSeconds === undefined) {
    ops.push({ op: "tcam.smooth", tau_seconds: 0.35 });
    explain.push("Smoothing tau 0.35s (the recipe default)");
  }
  if (o.deadZone) {
    ops.push({ op: "tcam.deadzone",
               w: o.deadZone[0], h: o.deadZone[1] });
    explain.push(`Dead zone ${o.deadZone[0]} × ${o.deadZone[1]}`);
  }
  if (o.damping !== undefined) {
    ops.push({ op: "tcam.damping", damping: o.damping });
    explain.push(`Damping ${o.damping}`);
  }
  if (o.maxSpeed !== undefined || o.maxAccel !== undefined) {
    ops.push({ op: "tcam.motion",
      ...(o.maxSpeed !== undefined ? { max_speed: o.maxSpeed } : {}),
      ...(o.maxAccel !== undefined ? { max_accel: o.maxAccel } : {}) });
    explain.push(
      (o.maxSpeed !== undefined ? `Max speed ${o.maxSpeed} px/s ` : "") +
      (o.maxAccel !== undefined ? `max accel ${o.maxAccel} px/s²` : ""));
  }
  if (o.axes) {
    ops.push({ op: "tcam.axes", axes: o.axes });
    explain.push(`Axes: ${o.axes}`);
  }
  if (o.adaptiveZoom || o.maxZoom !== undefined) {
    ops.push({ op: "tcam.zoom", enabled: true,
      ...(o.maxZoom !== undefined ? { max_zoom: o.maxZoom } : {}) });
    explain.push("Adaptive zoom" +
      (o.maxZoom !== undefined ? ` capped at ${o.maxZoom}×` : ""));
  }
  if (o.confidenceMin !== undefined) {
    ops.push({ op: "tcam.confidence", min: o.confidenceMin });
    explain.push(`Confidence threshold ${o.confidenceMin}`);
  }
  if (o.recipe === "conservative") {
    ops.push({ op: "tcam.smooth", tau_seconds: 0.45 });
    ops.push({ op: "tcam.confidence",
               min: Math.max(o.confidenceMin ?? 0.35, 0.0) });
    ops.push({ op: "tcam.loss", policy: "hold_last" });
    explain.push("Conservative tracking — gentler pursuit " +
      "(tau 0.45s), confidence ≥0.35, hold on loss");
  }
  if (o.lossPolicy) {
    ops.push({ op: "tcam.loss", policy: o.lossPolicy });
    explain.push(`Loss policy: ${o.lossPolicy.replace("_", "-")}`);
  }
  if (o.reacquireFrames !== undefined) {
    ops.push({ op: "tcam.loss",
               reacquire_frames: o.reacquireFrames });
    explain.push(`Reacquire over ${o.reacquireFrames} frames`);
  }
  if (o.recipe === "reacquire" && o.reacquireFrames === undefined) {
    ops.push({ op: "tcam.loss", reacquire_frames: 12 });
    explain.push("Reacquire over 12 frames (the recipe default)");
  }
  if (o.windowFrom !== undefined || o.windowTo !== undefined) {
    ops.push({ op: "tcam.window",
      ...(o.windowFrom !== undefined
        ? { from_frame: o.windowFrom } : {}),
      ...(o.windowTo !== undefined ? { to_frame: o.windowTo } : {}) });
    explain.push(`Window ${o.windowFrom ?? "—"} → ${o.windowTo ?? "—"}`);
  }
  if (o.preserveManual || o.overrideDelta) {
    ops.push({ op: "tcam.override", enabled: true,
      ...(o.overrideDelta ? { dx: o.overrideDelta[0],
                              dy: o.overrideDelta[1] } : {}),
      contribution_enabled: true });
    explain.push(o.preserveManual
      ? "Manual corrections preserved — the override family stays " +
        "enabled and composes on top (authored channels untouched)"
      : `Explicit correction (${o.overrideDelta![0]}, ` +
        `${o.overrideDelta![1]})`);
  }
  if (o.enable) {
    ops.push({ op: "tcam.enable" });
    explain.push("Enable the binding — with an enabled camera, " +
      "export renders it; preview draws without applying. " +
      "Refuses while an enabled follow exists on this camera.");
  }

  if (ops.length) {
    steps.push({ command: "trackcamera.ops",
      label: `configure the binding (${ops.length} op(s))` });
  }
  if (!ops.length) {
    empty.issues.push("nothing to do — add a recipe detail (preset, " +
      "framing, smoothing, zoom, loss policy, override) or " +
      "'enable it' to the request");
    return empty;
  }
  return { ok: true, steps, ops,
    targetTrackIds: targets.map((t) => t.id),
    targetCameraId: camId, timelineId: ctx.timelineId,
    explain, issues: [] };
}
