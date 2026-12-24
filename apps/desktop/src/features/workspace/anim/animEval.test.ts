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
  convertFrame,
  duplicateChannel,
  evaluate,
  evaluateTransform,
  isNeutral,
  makeChannel,
  moveChannel,
  REL_TOL,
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
