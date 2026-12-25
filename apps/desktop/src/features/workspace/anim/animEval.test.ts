/**
 * AVEP-1 — animation evaluator conformance tests (frontend side).
 *
 * Consumes the SAME vector file as backend/tests/test_avep1_animation.py
 * — discrete state compares exactly; floats within ABS_TOL/REL_TOL
 * (IA-R05). Direct unit cases mirror the backend contract tests.
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  ABS_TOL,
  AnimError,
  IDENTITY,
  applyMatrix,
  canonicalJson,
  channelFromJson,
  channelToJson,
  checkCurveDict,
  convertFrame,
  duplicateChannel,
  easingTangents,
  evaluate,
  evaluateTransform,
  isNeutral,
  makeChannel,
  moveChannel,
  REL_TOL,
  resolveTangent,
  splitChannel,
  transformMatrix,
  trimChannel,
  type Channel,
} from "./animEval";

const VECTORS = JSON.parse(readFileSync(
  resolve(process.cwd(),
          "../../backend/tests/data/anim_conformance_vectors.json"),
  "utf-8"));

const close = (got: number, exp: number) => {
  const d = Math.abs(got - exp);
  expect(d <= ABS_TOL || d <= REL_TOL * Math.abs(exp)).toBe(true);
};

describe("AVEP-1 contract units", () => {
  it("neutral params reproduce the identity matrix", () => {
    expect(transformMatrix({}, 100, 50)).toEqual(IDENTITY);
    expect(isNeutral({})).toBe(true);
    expect(isNeutral({ pos_x: 1 })).toBe(false);
  });

  it("rotation leaves the anchor pixel unmoved", () => {
    const m = transformMatrix({ rotation_deg: 90 }, 100, 50);
    const [x, y] = applyMatrix(m, 50, 25);
    close(x, 50); close(y, 25);
  });

  it("rejects unknown params, non-finite and out-of-range values", () => {
    expect(() => transformMatrix({ bogus: 1 }, 1, 1)).toThrow(AnimError);
    expect(() => transformMatrix({ pos_x: NaN }, 1, 1)).toThrow(AnimError);
    expect(() => transformMatrix({ opacity: 1.5 }, 1, 1)).toThrow(AnimError);
    expect(() => transformMatrix({ scale_x: 1e5 }, 1, 1)).toThrow(AnimError);
  });

  it("duplicate keyframes are rejected; input is sorted", () => {
    expect(() => makeChannel("pos_x", [
      { frame: 5, value: 1, interp: "linear" },
      { frame: 5, value: 2, interp: "linear" }])).toThrow(AnimError);
    const ch = makeChannel("pos_x", [
      { frame: 10, value: 9, interp: "linear" },
      { frame: 0, value: 1, interp: "linear" }]);
    expect(ch.keys.map((k) => k.frame)).toEqual([0, 10]);
  });

  it("move is origin-stable (IA-R02)", () => {
    const ch = makeChannel("pos_x",
      [{ frame: 0, value: 0, interp: "linear" },
       { frame: 10, value: 10, interp: "linear" }]);
    expect(moveChannel(ch)).toBe(ch);
  });

  it("canonical JSON: sorted keys, no spaces, ints normalized", () => {
    expect(canonicalJson({ b: 1.0, a: [2.0, { z: -0, y: 0.5 }] }))
      .toBe('{"a":[2,{"y":0.5,"z":0}],"b":1}');
    expect(() => canonicalJson({ x: NaN })).toThrow(AnimError);
  });

  it("channel JSON round-trips canonically", () => {
    const ch = makeChannel("scale_y",
      [{ frame: 0, value: 1, interp: "hold" },
       { frame: 8, value: 2, interp: "linear" }],
      { static_value: 1.5, id: "c1" });
    expect(channelFromJson(channelToJson(ch))).toEqual(ch);
    expect(canonicalJson(channelToJson(ch)))
      .toBe(canonicalJson(channelToJson(channelFromJson(channelToJson(ch)))));
  });
});

describe("shared conformance vectors", () => {
  it("eval_cases", () => {
    expect(VECTORS.eval_cases.length).toBeGreaterThanOrEqual(10);
    for (const c of VECTORS.eval_cases) {
      const ch = channelFromJson(c.channel);
      const got = evaluate(ch, c.frame);
      if (c.exact) expect(got).toBe(c.value);
      else close(got, c.value);
    }
  });

  it("matrix_cases", () => {
    for (const c of VECTORS.matrix_cases) {
      const m = transformMatrix(c.params, c.fitted_w, c.fitted_h);
      m.forEach((got, i) => close(got, c.matrix[i]));
    }
  });

  it("map_cases", () => {
    for (const c of VECTORS.map_cases) {
      const ctx = {
        tl_fps: { num: c.ctx.tl_fps[0], den: c.ctx.tl_fps[1] },
        src_fps: { num: c.ctx.src_fps[0], den: c.ctx.src_fps[1] },
        position: c.ctx.position, in_frame: c.ctx.in_frame,
        tl_frames: c.ctx.tl_frames,
      };
      const got = convertFrame(c.n, c.from, c.to, ctx);
      expect(got.num).toBe(c.num);
      expect(got.den).toBe(c.den);
    }
  });

  it("lifecycle_cases", () => {
    for (const c of VECTORS.lifecycle_cases) {
      const ch = channelFromJson(c.channel);
      if (c.op === "trim") {
        const out = trimChannel(ch, c.in ?? null, c.out ?? null);
        expect(out.keys.map((k) => k.frame)).toEqual(c.key_frames);
        for (const e of c.eval) {
          const got = evaluate(out, e.frame);
          if (e.exact) expect(got).toBe(e.value); else close(got, e.value);
        }
      } else {
        const [left, right] = splitChannel(ch, c.at);
        for (const [spec, chn] of [[c.left, left], [c.right, right]] as
             [{ key_frames: number[]; eval: { frame: number; value: number; exact?: boolean }[] }, Channel][]) {
          expect(chn.keys.map((k) => k.frame)).toEqual(spec.key_frames);
          for (const e of spec.eval) {
            const got = evaluate(chn, e.frame);
            if (e.exact) expect(got).toBe(e.value); else close(got, e.value);
          }
        }
      }
    }
  });
});

/* ── AVEP-2-I1 — bezier curve contract (mirrors test_avep2_i1_curves) ── */
describe("bezier curve contract", () => {
  it("manual tangents reproduce a straight ramp", () => {
    const ch = makeChannel("pos_x", [
      { frame: 0, value: 0, interp: "bezier",
        curve: { out: { mode: "manual", s: 1.0, w: 1 / 3 } } },
      { frame: 10, value: 10, interp: "hold",
        curve: { in: { mode: "manual", s: 1.0, w: 1 / 3 } } }]);
    for (let f = 0; f <= 10; f++) expect(evaluate(ch, f)).toBeCloseTo(f, 9);
  });

  it("flat/flat reproduces the ease_in_out smoothstep", () => {
    const bez = makeChannel("pos_x", [
      { frame: 0, value: 0, interp: "bezier",
        curve: { out: { mode: "flat" } } },
      { frame: 10, value: 10, interp: "hold",
        curve: { in: { mode: "flat" } } }]);
    const eio = makeChannel("pos_x", [
      { frame: 0, value: 0, interp: "ease_in_out" },
      { frame: 10, value: 10, interp: "hold" }]);
    for (let f = 0; f <= 10; f++) {
      expect(Math.abs(evaluate(bez, f) - evaluate(eio, f)))
        .toBeLessThanOrEqual(ABS_TOL);
    }
  });

  it("auto tangent is Fritsch-Carlson: zero at interior extrema", () => {
    const keys = [
      { frame: 0, value: 0, interp: "bezier" as const },
      { frame: 10, value: 10, interp: "bezier" as const },
      { frame: 20, value: 0, interp: "hold" as const }];
    expect(resolveTangent(keys, 1, "in")[0]).toBe(0);
    expect(resolveTangent(keys, 1, "out")[0]).toBe(0);
  });

  it("curve validation refusals", () => {
    expect(() => makeChannel("pos_x", [
      { frame: 0, value: 0, interp: "bezier",
        curve: { out: { mode: "manual", s: 1.0, w: 1.5 } } },
      { frame: 10, value: 10, interp: "hold" }])).toThrow(AnimError);
    expect(() => checkCurveDict(
      { out: { mode: "auto", s: 0 } })).toThrow(AnimError);
    expect(() => checkCurveDict(
      { in: { mode: "unified", s: 1, w: 0.3 },
        out: { mode: "unified", s: 2, w: 0.3 } })).toThrow(AnimError);
  });

  it("bounded param overshoot and scale zero-crossing refuse", () => {
    expect(() => makeChannel("opacity", [
      { frame: 0, value: 0.5, interp: "bezier",
        curve: { out: { mode: "manual", s: -2.0, w: 0.4 } } },
      { frame: 10, value: 0.5, interp: "hold",
        curve: { in: { mode: "manual", s: 0.0, w: 0.4 } } }]))
      .toThrow(AnimError);
    expect(() => makeChannel("scale_x", [
      { frame: 0, value: 1, interp: "bezier",
        curve: { out: { mode: "manual", s: -1.0, w: 0.9 } } },
      { frame: 10, value: -1, interp: "hold",
        curve: { in: { mode: "manual", s: -1.0, w: 0.9 } } }]))
      .toThrow(AnimError);
  });

  it("QM: reflected scale valid; continuous zero touch refused", () => {
    // entirely-negative reflected-scale curve — VALID
    const neg = makeChannel("scale_x", [
      { frame: 0, value: -1, interp: "bezier",
        curve: { out: { mode: "manual", s: 0.0, w: 0.36 } } },
      { frame: 10, value: -2, interp: "hold",
        curve: { in: { mode: "manual", s: 5.6, w: 0.34 } } }]);
    expect(evaluate(neg, 6)).toBeLessThan(-2);
    // same-sign positive endpoints, interior extremum touches zero —
    // the singular state is refused even though no endpoint is zero
    expect(() => makeChannel("scale_y", [
      { frame: 0, value: 1, interp: "bezier",
        curve: { out: { mode: "manual", s: -0.4, w: 1 / 3 } } },
      { frame: 10, value: 1, interp: "hold",
        curve: { in: { mode: "manual", s: 0.4, w: 1 / 3 } } }]))
      .toThrow(AnimError);
  });

  it("easing registry resolves to concrete manual tangents", () => {
    const [out, inn] = easingTangents("ease_in_out", 0, 1, 24);
    for (const sd of [out, inn]) {
      expect(sd.mode).toBe("manual");
      expect(sd.w).toBeGreaterThanOrEqual(0);
      expect(sd.w).toBeLessThanOrEqual(1);
    }
    expect(() => easingTangents("nope", 0, 1, 24)).toThrow(AnimError);
  });

  it("unknown interp evaluates honestly — refuses, not coerced", () => {
    const ch = makeChannel("pos_x", [
      { frame: 0, value: 0, interp: "linear" },
      { frame: 10, value: 10, interp: "linear" }]);
    const bad = { ...ch, keys: ch.keys.map((k, i) =>
      i === 0 ? { ...k, interp: "bogus" as never } : k) };
    expect(() => evaluate(bad, 5)).toThrow(AnimError);
  });
});
