/** AVEP-4-I4 — bounded tracking-workspace grammar.
 *
 * The workspace-local intent families that no domain grammar already
 * covers: lost/unavailable navigation, low-confidence navigation,
 * explicit-coordinate corrections, non-mutating review filters and
 * state explanations. It produces an ORDERED plan of steps — governed
 * steps (command set) preview + commit one at a time exactly like
 * every domain plan; presentation steps (command === null) execute
 * as disclosed workspace actions on Apply — a navigation, a review
 * filter or an explanation, never a mutation and never a silent
 * retarget.
 *
 * Everything else about tracking routes through the existing bounded
 * grammars (track.* / mask.* / trackcamera.*) — this grammar is
 * intentionally narrow and checked AFTER those so their precedence
 * is preserved.
 *
 * Grammar (bounded):
 *   locate lost    find|locate|go to|take me to the lost|unavailable|
 *                  occluded frames|intervals|observations [on track X]
 *   locate weak    low-confidence|weak|uncertain observations
 *                  [below N%|below 0.N]
 *   correct to xy  move|place|correct (the target) to (x, y)
 *                  [at frame N]
 *   review filter  show only lost|corrected|observed|unavailable|
 *                  occluded|low-confidence | show everything|clear
 *                  the filter
 *   explain        why is (this|the target) lost|unavailable|… |
 *                  what does lost|unverified|… mean
 */
import type {
  TimelineClip, TimelineDetail, TrackObsKind,
  TrackingObservation, TrackingTrackRow,
} from "../../../api/types";
import {
  lostIntervals, lowConfidenceFrames,
} from "../tracking/trackingMath";

export const TRACKING_WS_TRIGGER =
  /\b(?:find|locate|go to|take me to|jump to|next|previous)\b[^.\n]{0,48}?\b(?:lost|unavailable|occluded|low[- ]?confidence|weak|uncertain)\w*|\bshow\s+only\b|\bclear\s+(?:the\s+)?filter\b|\bshow\s+every(?:thing|state)s?\b|\bwhy\b[^.\n]{0,40}\b(?:lost|unavailable|unverified|occluded|disabled)\b|\bwhat\s+(?:does|is)\b[^.\n]{0,40}\b(?:lost|unavailable|unverified|occluded|interpolated|predicted|corrected)\b|\b(?:move|place|correct|pin|put)\b[^.\n]{0,40}\bto\s*\(?\s*-?\d+\s*[,x× ]\s*-?\d+\s*\)?/i;

export interface WsOverrides {
  navKind?: "lost" | "lowconf";
  navDir?: 1 | -1;
  threshold?: number;
  correctPoint?: [number, number];
  correctFrame?: number;
  stateFilter?: TrackObsKind | "lowconf" | "clear";
  explainTopic?: string;
}

export interface WsIntent {
  understood: string[];
  issues: string[];
  overrides: WsOverrides;
}

const STATE_WORDS: Array<[RegExp, TrackObsKind]> = [
  [/\blost\b/i, "lost"],
  [/\bunavailable\b/i, "unavailable"],
  [/\boccluded\b/i, "occluded"],
  [/\bcorrected\b/i, "corrected"],
  [/\bobserved\b/i, "observed"],
  [/\bpredicted\b/i, "predicted"],
  [/\binterpolated\b/i, "interpolated"],
];

export function parseTrackingWsIntent(text: string): WsIntent {
  const understood: string[] = [];
  const issues: string[] = [];
  const o: WsOverrides = {};

  /* explicit-coordinate correction — 'move it to (412, 87)'. */
  const cc = text.match(
    /\b(?:move|place|correct|pin|put)\b[^.\n]{0,40}\bto\s*\(?\s*(-?\d+)\s*[,x× ]\s*(-?\d+)\s*\)?/i);
  if (cc) {
    o.correctPoint = [Number(cc[1]), Number(cc[2])];
    const fm = text.match(/\b(?:at|on|for)\s*(?:source\s+)?frame\s*(\d+)\b/i);
    if (fm) o.correctFrame = Number(fm[1]);
    understood.push(
      `correct the target to (${cc[1]}, ${cc[2]})` +
      (fm ? ` at source frame ${fm[1]}` : " at the playhead"));
  }

  /* lost navigation. */
  const nav = text.match(
    /\b(find|locate|go to|take me to|jump to|next|previous|prev)\b[^.\n]{0,48}?\b(lost|unavailable|occluded|low[- ]?confidence|weak|uncertain)\w*/i);
  if (nav) {
    const dir: 1 | -1 =
      /prev|previous/i.test(nav[1]) ? -1 : 1;
    const lowconf = /confidence|weak|uncertain/i.test(nav[2]);
    o.navKind = lowconf ? "lowconf" : "lost";
    o.navDir = dir;
    understood.push(
      `navigate to the ${dir > 0 ? "next" : "previous"} ` +
      (lowconf ? "low-confidence observation" : "lost interval"));
    const th = text.match(/\bbelow\s+(\d+(?:\.\d+)?)\s*(%|percent)?/i);
    if (th && lowconf) {
      const v = Number(th[1]);
      o.threshold = th[2] ? v / 100 : (v > 1 ? v / 100 : v);
      understood.push(`threshold ${o.threshold}`);
    }
  }

  /* review filters. */
  const only = text.match(
    /\bshow\s+only\s+([a-z -]{3,40})\b/i);
  const clearF = text.match(
    /\bclear\s+(?:the\s+)?filter\b|\bshow\s+every(?:thing|state)s?\b|\b(?:no|remove\s+the)\s+filter\b/i);
  if (only) {
    const w = only[1].toLowerCase();
    if (/low[- ]?confidence|weak|uncertain/.test(w)) {
      o.stateFilter = "lowconf";
      understood.push("filter: low-confidence observations only");
    } else {
      const st = STATE_WORDS.find(([re]) => re.test(w));
      if (st) {
        o.stateFilter = st[1];
        understood.push(`filter: ${st[1]} observations only`);
      }
    }
  }
  if (clearF) {
    o.stateFilter = "clear";
    understood.push("clear the review filter");
  }
  if (only && clearF) {
    issues.push("both a state filter and 'show everything' — say one");
  }

  /* state explanation. */
  const ex = text.match(
    /\b(why|explain|what does|what is|what's|how come)\b/i);
  if (ex && !o.navKind && !o.stateFilter && !o.correctPoint) {
    const st = STATE_WORDS.find(([re]) => re.test(text));
    const unv = /\bunverified\b/i.test(text);
    const dis = /\bdisabled\b/i.test(text);
    if (st || unv || dis || /\bconfidence\b/i.test(text)) {
      o.explainTopic = unv ? "unverified"
        : dis ? "disabled"
        : st ? st[1]
        : "confidence";
      understood.push(`explain '${o.explainTopic}'`);
    }
  }

  return { understood, issues, overrides: o };
}

/* ── plan ───────────────────────────────────────────────────────── */

export interface WsStep {
  label: string;
  command: string | null;
  ops?: Record<string, unknown>[];
  payload?: Record<string, unknown>;
  navSrcFrame?: number;
  filter?: Record<string, unknown>;
  explain?: string[];
}

export interface WsPlan {
  ok: boolean;
  label: string;
  steps: WsStep[];
  explain: string[];
  issues: string[];
  targetTrackId: string | null;
}

export function planTrackingWs(
  intent: WsIntent, ctx: {
    clip: TimelineClip;
    detail: TimelineDetail;
    track: TrackingTrackRow | null;
    srcFrame: number | null;
    srcFrames: number;
  },
): WsPlan {
  const o = intent.overrides;
  const issues = [...intent.issues];
  const explain: string[] = [];
  const steps: WsStep[] = [];
  const t = ctx.track;
  const obs: TrackingObservation[] = t?.doc.observations ?? [];

  const needTarget = (): boolean => {
    if (!t) {
      issues.push("no tracked target is selected — pick one in the " +
        "targets rail first; the planner never invents a target");
      return false;
    }
    return true;
  };

  /* ── locate lost intervals ── */
  if (o.navKind === "lost") {
    if (needTarget()) {
      const spans = lostIntervals(obs);
      if (!spans.length) {
        explain.push(
          `'${t!.name}' has no lost, unavailable or occluded ` +
          "intervals — every frame carries an observed, corrected, " +
          "predicted or interpolated row");
        steps.push({ label: "explain: nothing lost", command: null,
                     explain });
      } else {
        const cur = ctx.srcFrame ?? -1;
        const dir = o.navDir ?? 1;
        const pick = dir > 0
          ? spans.find((s) => s.from > cur) ?? spans[0]
          : [...spans].reverse().find((s) => s.to < cur)
            ?? spans[spans.length - 1];
        explain.push(
          `${spans.length} lost/unavailable interval(s) on ` +
          `'${t!.name}' — source frames ` +
          spans.map((s) =>
            s.from === s.to ? `${s.from}` : `${s.from}–${s.to}`)
            .join(", "));
        steps.push({
          label: `go to lost interval @${pick.from}`,
          command: null, navSrcFrame: pick.from,
          explain });
      }
    }
  }

  /* ── locate low-confidence observations ── */
  if (o.navKind === "lowconf") {
    if (needTarget()) {
      const min = o.threshold ?? 0.6;
      const lows = lowConfidenceFrames(obs, min);
      if (!lows.length) {
        explain.push(`no observations below confidence ${min} on ` +
          `'${t!.name}'`);
        steps.push({ label: "explain: none below threshold",
                     command: null, explain });
      } else {
        const cur = ctx.srcFrame ?? -1;
        const pick = (o.navDir ?? 1) > 0
          ? lows.find((x) => x.frame > cur) ?? lows[0]
          : [...lows].reverse().find((x) => x.frame < cur)
            ?? lows[lows.length - 1];
        explain.push(
          `${lows.length} observation(s) below confidence ${min} ` +
          `on '${t!.name}' — lowest ${pick.conf.toFixed(2)} at ` +
          `frame ${pick.frame}`);
        steps.push({
          label: `go to low-confidence @${pick.frame}`,
          command: null, navSrcFrame: pick.frame,
          explain });
      }
    }
  }

  /* ── explicit-coordinate correction ── */
  if (o.correctPoint) {
    if (needTarget()) {
      const frame = o.correctFrame ?? ctx.srcFrame;
      if (frame === null) {
        issues.push("no source frame is presented at the playhead — " +
          "name 'at frame N' or move the playhead inside the clip");
      } else if (t!.kind === "rect") {
        issues.push("coordinate corrections on a region track need " +
          "a rectangle — drag it on the canvas; this grammar only " +
          "pins point tracks");
      } else {
        steps.push({
          label: `correct '${t!.name}' @${frame} → ` +
            `(${o.correctPoint[0]}, ${o.correctPoint[1]})`,
          command: "track.ops",
          ops: [{ op: "trk.correct", frame,
                  geometry: { point: o.correctPoint } }],
        });
      }
    }
  }

  /* ── review filters ── */
  if (o.stateFilter === "clear") {
    steps.push({ label: "clear the review filter", command: null,
                 filter: { state: null, enabledOnly: false,
                           belowConfidence: null } });
  } else if (o.stateFilter === "lowconf") {
    steps.push({ label: "filter: low-confidence only", command: null,
                 filter: { state: null, enabledOnly: false,
                           belowConfidence: o.threshold ?? 0.6 } });
  } else if (o.stateFilter) {
    steps.push({ label: `filter: ${o.stateFilter} only`,
                 command: null,
                 filter: { state: o.stateFilter, enabledOnly: false,
                           belowConfidence: null } });
  }

  /* ── explanations ── */
  if (o.explainTopic) {
    const topic = o.explainTopic;
    const lines: string[] = [];
    const at = ctx.srcFrame;
    const row = at !== null
      ? obs.find((x) => x.frame === at) : undefined;
    if (t && row) {
      lines.push(
        `at source frame ${at}, '${t.name}' is '${row.kind}'` +
        (row.confidence !== null && row.confidence !== undefined
          ? ` (confidence ${row.confidence.toFixed(2)})` : ""));
      if (row.kind === "lost" || row.kind === "unavailable"
          || row.kind === "occluded") {
        lines.push(
          `${row.kind} means the engine could not measure the ` +
          "target there — it is an honest absence, not a hidden " +
          "guess; correct it by hand, retrack the interval, or " +
          "leave it for the interp/bridging policy to span.");
      }
      if (row.kind === "predicted" || row.kind === "interpolated") {
        lines.push(`${row.kind} rows are policy-derived between ` +
          "measured rows — they are not engine measurements and " +
          "are never presented as such.");
      }
      if (row.kind === "corrected") {
        lines.push("a manual correction is user authority — " +
          "engine proposals never overwrite it.");
      }
    }
    if (topic === "unverified") {
      lines.push("'unverified source mapping' on the canvas means " +
        "the decoded frame's presentation window could not be " +
        "confirmed — overlays still draw in source coordinates but " +
        "the badge says the pixel identity is not verified.");
    }
    if (topic === "disabled") {
      lines.push("a disabled target keeps its committed document " +
        "but contributes nothing to runs, bindings or camera " +
        "evaluation — enable it as a governed op.");
    }
    if (topic === "confidence") {
      lines.push("confidence is the engine's match score per row " +
        "— rows below min_confidence become 'lost'; the " +
        "low-confidence navigator walks the weakest rows first.");
    }
    if (!lines.length) {
      lines.push("nothing unusual at the playhead — ask about " +
        "lost/unavailable/occluded/predicted/interpolated/" +
        "corrected rows, 'unverified', 'disabled' or 'confidence'.");
    }
    steps.push({ label: `explain '${topic}'`, command: null,
                 explain: lines });
  }

  if (!steps.length && !issues.length) {
    issues.push(
      "no supported tracking-workspace instruction — try 'find " +
      "lost frames', 'next low-confidence observation', 'move it " +
      "to (x, y)', 'show only corrected', 'clear the filter', or " +
      "'why is this lost'");
  }

  return {
    ok: steps.length > 0,
    label: steps.map((s) => s.label).join(" → "),
    steps, explain, issues,
    targetTrackId: t?.id ?? null,
  };
}
