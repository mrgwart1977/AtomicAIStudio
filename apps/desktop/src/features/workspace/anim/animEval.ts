/**
 * AVEP-1 — foundational animation contracts, TypeScript mirror.
 *
 * Conformant frontend evaluator for interactive editing (IA-R05): the
 * authoritative implementation is backend/app/domain/animation.py —
 * this file mirrors it exactly: same parameter registry, same affine
 * convention (column-vector M = T(pos)·T(anchor)·R·S·T(−anchor)), same
 * canonical operation ordering, same lifecycle rules (IA-R03
 * non-destructive, boundary keys only on hold/linear crossings), same
 * canonical serialization. Discrete state compares EXACTLY; floats
 * within ABS_TOL/REL_TOL — verified against the shared vectors in
 * backend/tests/data/anim_conformance_vectors.json.
 */

export const TIME_DOMAINS = ["clip_local", "source_content", "composition", "normalized"] as const;
export type TimeDomain = (typeof TIME_DOMAINS)[number];
export const INTERP_MODES = ["hold", "linear", "ease_in_out"] as const;
export type InterpMode = (typeof INTERP_MODES)[number];

export const ABS_TOL = 1e-6;
export const REL_TOL = 1e-9;

export class AnimError extends Error {
  constructor(msg: string) {
    super(msg);
    this.name = "AnimError";
  }
}

const fail = (msg: string): never => {
  throw new AnimError(msg);
};

/* ── Canonical parameter registry (IA-R04) ─────────────────────────── */

export interface ParamSpec {
  name: string;
  default: number;
  minimum: number | null;
  maximum: number | null;
}

const SPECS: readonly ParamSpec[] = [
  { name: "pos_x", default: 0, minimum: null, maximum: null },
  { name: "pos_y", default: 0, minimum: null, maximum: null },
  { name: "scale_x", default: 1, minimum: -1e4, maximum: 1e4 },
  { name: "scale_y", default: 1, minimum: -1e4, maximum: 1e4 },
  { name: "rotation_deg", default: 0, minimum: null, maximum: null },
  { name: "anchor_x", default: 0.5, minimum: 0, maximum: 1 },
  { name: "anchor_y", default: 0.5, minimum: 0, maximum: 1 },
  { name: "opacity", default: 1, minimum: 0, maximum: 1 },
];

export const PARAMS: Record<string, ParamSpec> = Object.fromEntries(
  SPECS.map((s) => [s.name, s]));
export const SCALE_LINKED_DEFAULT = true;
export const NEUTRAL: Record<string, number> = Object.fromEntries(
  SPECS.map((s) => [s.name, s.default]));

const finiteNumber = (v: unknown, name: string): number => {
  if (typeof v !== "number" || typeof v === "boolean") {
    fail(`${name}: expected a number`);
  }
  const f = v as number;
  if (!Number.isFinite(f)) fail(`${name}: value must be finite`);
  return f;
};

export function validateParams(params: unknown): Record<string, number> {
  if (params === null || typeof params !== "object" || Array.isArray(params)) {
    fail("transform params must be an object");
  }
  const out: Record<string, number> = {};
  for (const [k, v] of Object.entries(params as Record<string, unknown>)) {
    const spec = PARAMS[k];
    if (spec === undefined) fail(`unknown parameter '${k}'`);
    const f = finiteNumber(v, k);
    if (spec.minimum !== null && f < spec.minimum) {
      fail(`${k}: ${f} below minimum ${spec.minimum}`);
    }
    if (spec.maximum !== null && f > spec.maximum) {
      fail(`${k}: ${f} above maximum ${spec.maximum}`);
    }
    out[k] = f;
  }
  return out;
}

export function resolvedParams(params: unknown): Record<string, number> {
  return { ...NEUTRAL, ...validateParams(params ?? {}) };
}

export function isNeutral(params: unknown): boolean {
  try {
    const p = resolvedParams(params);
    return Object.keys(NEUTRAL).every((k) => p[k] === NEUTRAL[k]);
  } catch {
    return false;
  }
}

/* ── Canonical affine matrix — [a,b,c,d,e,f] for [[a,c,e],[b,d,f],[0,0,1]] */

export type Matrix = [number, number, number, number, number, number];
export const IDENTITY: Matrix = [1, 0, 0, 1, 0, 0];

/** m1·m2 — apply m2 first, then m1 (column-vector convention). */
export function matMul(m1: Matrix, m2: Matrix): Matrix {
  const [a1, b1, c1, d1, e1, f1] = m1;
  const [a2, b2, c2, d2, e2, f2] = m2;
  return [
    a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
    a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
    a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1,
  ];
}

const translate = (tx: number, ty: number): Matrix => [1, 0, 0, 1, tx, ty];
const rotate = (deg: number): Matrix => {
  const r = (deg * Math.PI) / 180;
  const c = Math.cos(r);
  const s = Math.sin(r);
  return [c, s, -s, c, 0, 0];
};
const scale = (sx: number, sy: number): Matrix => [sx, 0, 0, sy, 0, 0];

/**
 * M = T(pos)·T(anchor)·R·S·T(−anchor) over the fitted rect — the same
 * left-to-right fold as the Python mirror; ordering is part of the
 * numerical-conformance contract, not just the algebraic result.
 */
export function transformMatrix(
  params: unknown, fittedW: number, fittedH: number,
): Matrix {
  const p = resolvedParams(params);
  const ax = p["anchor_x"] * fittedW;
  const ay = p["anchor_y"] * fittedH;
  let m = matMul(translate(p["pos_x"] + ax, p["pos_y"] + ay),
                 rotate(p["rotation_deg"]));
  m = matMul(m, scale(p["scale_x"], p["scale_y"]));
  return matMul(m, translate(-ax, -ay));
}

export function applyMatrix(m: Matrix, x: number, y: number): [number, number] {
  const [a, b, c, d, e, f] = m;
  return [a * x + c * y + e, b * x + d * y + f];
}

/* ── Channels and keyframes (IA-R01/02) ────────────────────────────── */

export interface Keyframe {
  frame: number;
  value: number;
  interp: InterpMode;
  /** Reserved — future bezier/ease segment metadata. */
  curve?: Record<string, unknown> | null;
}

export interface Channel {
  param: string;
  time_domain: TimeDomain;
  enabled: boolean;
  keys: readonly Keyframe[];
  static_value: number | null;
  id: string | null;
}

const checkChannel = (ch: Channel): void => {
  const spec = PARAMS[ch.param];
  if (spec === undefined) fail(`channel on unknown parameter '${ch.param}'`);
  if (!(TIME_DOMAINS as readonly string[]).includes(ch.time_domain)) {
    fail(`unknown time_domain '${ch.time_domain}'`);
  }
  const checkBound = (f: number, what: string) => {
    if (spec.minimum !== null && f < spec.minimum) {
      fail(`${ch.param}: ${what} below minimum`);
    }
    if (spec.maximum !== null && f > spec.maximum) {
      fail(`${ch.param}: ${what} above maximum`);
    }
  };
  if (ch.static_value !== null) checkBound(finiteNumber(ch.static_value, ch.param), "static value");
  let prev = -1;
  for (const k of ch.keys) {
    if (!Number.isInteger(k.frame) || k.frame < 0) {
      fail("keyframe frame must be a non-negative integer");
    }
    if (k.frame <= prev) {
      fail("keyframe frames must be strictly increasing (duplicates rejected)");
    }
    prev = k.frame;
    if (!(INTERP_MODES as readonly string[]).includes(k.interp)) {
      fail(`unknown interp '${k.interp}'`);
    }
    checkBound(finiteNumber(k.value, ch.param), "keyframe value");
  }
};

export function makeChannel(
  param: string,
  keys: readonly Keyframe[],
  opts?: Partial<Channel>,
): Channel {
  const ch: Channel = {
    param,
    time_domain: opts?.time_domain ?? "clip_local",
    enabled: opts?.enabled ?? true,
    static_value: opts?.static_value ?? null,
    id: opts?.id ?? null,
    keys: [...keys].sort((a, b) => a.frame - b.frame),
  };
  checkChannel(ch);
  return ch;
}

const staticOf = (ch: Channel): number =>
  ch.static_value ?? PARAMS[ch.param]?.default ?? fail("unknown param");

/**
 * Deterministic value of `channel` at integer `frame` — identical
 * branch/order structure to Python evaluate(): disabled/empty → static;
 * outside ends → endpoint values; on-key → key value; hold keeps left;
 * linear lerps; ease_in_out applies 3t²−2t³.
 */
export function evaluate(channel: Channel, frame: number): number {
  if (!Number.isInteger(frame)) fail("evaluate: frame must be an integer");
  if (!channel.enabled || channel.keys.length === 0) return staticOf(channel);
  const keys = channel.keys;
  if (frame <= keys[0].frame) return keys[0].value;
  if (frame >= keys[keys.length - 1].frame) return keys[keys.length - 1].value;
  let hi = 1;
  while (keys[hi].frame <= frame) hi += 1;
  const lo = keys[hi - 1];
  if (lo.interp === "hold") return lo.value;
  let t = (frame - lo.frame) / (keys[hi].frame - lo.frame);
  if (lo.interp === "ease_in_out") t = t * t * (3.0 - 2.0 * t);
  return lo.value + t * (keys[hi].value - lo.value);
}

export function evaluateTransform(
  channels: Record<string, Channel>, frame: number,
): Record<string, number> {
  const out: Record<string, number> = { ...NEUTRAL };
  for (const [name, ch] of Object.entries(channels)) {
    if (!(name in PARAMS)) fail(`channel on unknown parameter '${name}'`);
    out[name] = evaluate(ch, frame);
  }
  return out;
}

/* ── Time-domain mapping (IA-R01) — exact rational math ────────────── */

export interface Rational {
  num: number;
  den: number;
}

const gcd = (a: number, b: number): number => (b === 0 ? a : gcd(b, a % b));

/** Normalize a rational to lowest terms, den > 0 (mirrors Fraction). */
export function rational(num: number, den: number): Rational {
  if (den === 0) fail("rational: zero denominator");
  const g = gcd(Math.abs(num), Math.abs(den));
  const n = num / g;
  const d = den / g;
  return d < 0 ? { num: -n, den: -d } : { num: n, den: d };
}

const ratMul = (x: Rational, y: Rational): Rational =>
  rational(x.num * y.num, x.den * y.den);
const ratAdd = (x: Rational, y: Rational): Rational =>
  rational(x.num * y.den + y.num * x.den, x.den * y.den);
const ratDiv = (x: Rational, y: Rational): Rational =>
  rational(x.num * y.den, x.den * y.num);

export interface FrameCtx {
  tl_fps: Rational;
  src_fps: Rational;
  position: number;
  in_frame: number;
  tl_frames: number;
}

/**
 * Convert a frame coordinate between time domains via clip_local —
 * exact integer rational arithmetic (mirrors the Fraction path).
 */
export function convertFrame(n: number, src: TimeDomain, dst: TimeDomain,
                             ctx: FrameCtx): Rational {
  if (!(TIME_DOMAINS as readonly string[]).includes(src) ||
      !(TIME_DOMAINS as readonly string[]).includes(dst)) {
    fail(`unknown time domain ${src} or ${dst}`);
  }
  if (!Number.isInteger(n)) fail("convertFrame: n must be an integer frame");
  if (ctx.tl_fps.num <= 0 || ctx.src_fps.num <= 0) {
    fail("fps values must be positive");
  }
  let cl: Rational;
  if (src === "clip_local") cl = rational(n, 1);
  else if (src === "source_content") {
    cl = ratDiv(rational(n - ctx.in_frame, 1), ratDiv(ctx.src_fps, ctx.tl_fps));
  } else if (src === "composition") cl = rational(n - ctx.position, 1);
  else cl = rational(n, 1);
  if (dst === "clip_local") return cl;
  if (dst === "source_content") {
    return ratAdd(rational(ctx.in_frame, 1),
                  ratMul(cl, ratDiv(ctx.src_fps, ctx.tl_fps)));
  }
  if (dst === "composition") {
    return ratAdd(rational(ctx.position, 1), cl);
  }
  return rational(cl.num, cl.den * ctx.tl_frames);
}

/* ── Lifecycle (IA-R03) — non-destructive, continuity-preserving ───── */

const BOUNDARY_SAFE: readonly InterpMode[] = ["hold", "linear"];

const segmentInterp = (channel: Channel, frame: number): InterpMode => {
  const keys = channel.keys;
  if (keys.length === 0 || frame <= keys[0].frame) {
    return keys.length ? keys[0].interp : "hold";
  }
  for (let i = 1; i < keys.length; i++) {
    if (keys[i].frame > frame) return keys[i - 1].interp;
  }
  return "hold";
};

/** Boundary keys only where eval-neutral — see animation.py for the
 *  curve-family rationale (a key inside a curve segment re-parameterizes
 *  it; preserved original endpoints carry continuity instead). */
const withBoundary = (keys: readonly Keyframe[], channel: Channel,
                      frame: number): readonly Keyframe[] => {
  if (keys.some((k) => k.frame === frame)) return keys;
  const interp = segmentInterp(channel, frame);
  if (!BOUNDARY_SAFE.includes(interp)) return keys;
  const bk: Keyframe = { frame, value: evaluate(channel, frame), interp };
  return [...keys, bk].sort((a, b) => a.frame - b.frame);
};

export function trimChannel(
  channel: Channel, inF: number | null, outF: number | null,
): Channel {
  let keys = channel.keys;
  if (inF !== null) {
    if (inF < 0) fail("trim in_f must be >= 0");
    keys = withBoundary(keys, channel, inF);
  }
  if (outF !== null) {
    if (outF < 0) fail("trim out_f must be >= 0");
    keys = withBoundary(keys, channel, outF);
  }
  return { ...channel, keys };
}

export function splitChannel(
  channel: Channel, at: number, rightId: string | null = null,
): [Channel, Channel] {
  if (!Number.isInteger(at) || at < 0) {
    fail("split frame must be a non-negative integer");
  }
  const keys = withBoundary(channel.keys, channel, at);
  return [{ ...channel, keys },
          { ...channel, id: rightId ?? channel.id, keys }];
}

/** Clip move/re-track: channel returned UNCHANGED — IA-R02 stable
 *  animation origin, expressed explicitly for callers and tests. */
export function moveChannel(channel: Channel): Channel {
  return channel;
}

export function duplicateChannel(channel: Channel, newId: string | null = null): Channel {
  return { ...channel, id: newId ?? channel.id };
}

/* ── Canonical serialization (IA-R05) ──────────────────────────────── */

const canon = (v: unknown): unknown => {
  if (typeof v === "number") {
    if (!Number.isFinite(v)) fail("non-finite value is not serializable");
    if (v === 0) return 0;
    return Number.isInteger(v) ? Math.trunc(v) : v;
  }
  if (Array.isArray(v)) return v.map(canon);
  if (v !== null && typeof v === "object") {
    const o: Record<string, unknown> = {};
    for (const k of Object.keys(v as Record<string, unknown>).sort()) {
      o[k] = canon((v as Record<string, unknown>)[k]);
    }
    return o;
  }
  return v;
};

/** Byte-exact canonical serialization shared with the Python mirror:
 *  sorted keys, no whitespace, integral floats as ints. */
export function canonicalJson(obj: unknown): string {
  return JSON.stringify(canon(obj));
}

export function channelToJson(ch: Channel): Record<string, unknown> {
  return {
    param: ch.param,
    time_domain: ch.time_domain,
    enabled: ch.enabled,
    static_value: ch.static_value,
    id: ch.id,
    keys: ch.keys.map((k) => ({
      frame: k.frame,
      value: k.value,
      interp: k.interp,
      ...(k.curve !== undefined && k.curve !== null ? { curve: k.curve } : {}),
    })),
  };
}

export function channelFromJson(d: unknown): Channel {
  if (d === null || typeof d !== "object" || Array.isArray(d)) {
    fail("channel must be an object");
  }
  const o = d as Record<string, unknown>;
  const ch: Channel = {
    param: o.param as string,
    time_domain: (o.time_domain as TimeDomain) ?? "clip_local",
    enabled: Boolean(o.enabled ?? true),
    static_value: (o.static_value as number | null) ?? null,
    id: (o.id as string | null) ?? null,
    keys: ((o.keys as Record<string, unknown>[]) ?? []).map((k) => ({
      frame: k.frame as number,
      value: k.value as number,
      interp: (k.interp as InterpMode) ?? "linear",
      curve: (k.curve as Record<string, unknown> | null) ?? undefined,
    })),
  };
  checkChannel(ch);
  return ch;
}
