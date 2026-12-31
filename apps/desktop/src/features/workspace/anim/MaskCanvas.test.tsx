/** AVEP-4-I2-Q1 — geometry-canvas drag pacing.
 *
 * The WV2 driver dispatches synthetic PointerEvents. React 18
 * auto-batches setDraft: a synchronous dispatch burst never lets the
 * canvas re-render (the path reads unchanged) AND end()'s render
 * closure still sees draft=null at pointerup, so onChange never
 * fires. These tests pin the mechanism — the burst fails, yielded
 * dispatch delivers the edited shape — so the desktop driver's
 * pacing contract is verified at the same React event semantics it
 * runs under.
 */
import { describe, expect, it, vi } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { createElement } from "react";
import { MaskCanvas } from "./MaskCanvas";
import type { MaskShape } from "./maskBridge";

const POLY: MaskShape = { kind: "polygon", polygon: {
  fill_rule: "nonzero",
  vertices: [
    { id: "v0", x: 60, y: 36 },
    { id: "v1", x: 100, y: 36 },
    { id: "v2", x: 80, y: 60 }] } } as unknown as MaskShape;

const pe = (type: string, target: Element, x: number, y: number) =>
  target.dispatchEvent(new PointerEvent(type, {
    bubbles: true, clientX: x, clientY: y,
    pointerId: 1, isPrimary: true, button: 0, buttons: 1 }));

const tick = (ms: number) => new Promise((r) => setTimeout(r, ms));

function setup() {
  const onChange = vi.fn();
  const { container } = render(createElement(MaskCanvas, {
    shape: POLY, srcW: 160, srcH: 96, busy: false, onChange }));
  const svg = container.querySelector("svg")!;
  /* jsdom rects are all-zero — pin a layout so clientX maps 1:1 to
   * source space (s = (srcW+2*PAD)/width = 1; src = client - PAD). */
  svg.getBoundingClientRect = () => ({
    x: 0, y: 0, left: 0, top: 0, right: 208, bottom: 144,
    width: 208, height: 144, toJSON: () => ({}) }) as DOMRect;
  const handle = container.querySelector(
    '[data-testid="mask-handle-v0"]')!;
  const path = () => container.querySelector(
    '[data-testid="mask-canvas-shape"]')!.getAttribute("d");
  return { onChange, svg, handle, path };
}

describe("MaskCanvas pointer pacing", () => {
  it("synchronous dispatch burst leaves draft uncommitted "
    + "(the WV2-U2 failure signature)", () => {
    const { onChange, svg, handle, path } = setup();
    const d0 = path();
    pe("pointerdown", handle, 60, 36);
    for (let i = 1; i <= 6; i++) {
      pe("pointermove", svg, 60 - i, 36 - i);
    }
    expect(path()).toBe(d0);          // batched — no mid-drag render
    pe("pointerup", svg, 54, 30);
    expect(onChange).not.toHaveBeenCalled(); // end() saw draft=null
    cleanup();
  });

  it("yielded dispatch delivers the dragged shape to onChange",
    async () => {
      const { onChange, svg, handle, path } = setup();
      const d0 = path();
      pe("pointerdown", handle, 60, 36);
      await tick(20);
      for (let i = 1; i <= 6; i++) {
        pe("pointermove", svg, 60 - i * 3, 36 - i * 2);
        await tick(20);
      }
      const dMid = path();
      expect(dMid).not.toBe(d0);      // draft rendered mid-drag
      pe("pointerup", svg, 42, 24);
      await tick(30);
      expect(onChange).toHaveBeenCalledTimes(1);
      const delivered = onChange.mock.calls[0][0] as {
        polygon: { vertices: { id: string; x: number; y: number }[] } };
      const v0 = delivered.polygon.vertices.find((v) => v.id === "v0")!;
      expect(v0.x).not.toBe(60);
      expect(v0.y).not.toBe(36);
      cleanup();
    });
});
