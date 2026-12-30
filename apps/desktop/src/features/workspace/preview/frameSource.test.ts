/* P-6 regression — a seek that outlives the fast-path `seeked` bound
 * must still repaint the composite on the late landing; a stale
 * pre-seek draw must never freeze on the canvas (the deterministic
 * "canvas stuck at the pre-seek frame" defect the desktop harness
 * surfaced on cold sources). */
import { describe, expect, it, vi } from "vitest";

vi.mock("../../../api/client", () => ({
  fetchAssetObjectUrl: vi.fn(async () => "blob:asset"),
  fetchProxyObjectUrl: vi.fn(async () => "blob:proxy"),
  fetchSegmentObjectUrl: vi.fn(async () => "blob:seg"),
}));

import {
  ImageFrameSource, SegmentFrameSource, SourcePool, VideoFrameSource,
} from "./frameSource";

interface FakeEl {
  videoWidth: number;
  videoHeight: number;
  currentTime: number;
  paused: boolean;
  plays: number;
  listeners: Record<string, Array<(...a: unknown[]) => void>>;
  rvfc: Array<(n: number, m: { mediaTime?: number }) => void>;
  addEventListener(ev: string, fn: (...a: unknown[]) => void): void;
  removeEventListener(ev: string, fn: (...a: unknown[]) => void): void;
  requestVideoFrameCallback(
    cb: (n: number, m: { mediaTime?: number }) => void): number;
  play(): Promise<void>;
  pause(): void;
  seeked(): void;
  present(mediaTime: number): void;
}

const fakeEl = (): FakeEl => ({
  videoWidth: 640, videoHeight: 360, currentTime: 0,
  paused: true, plays: 0,
  listeners: {}, rvfc: [],
  addEventListener(ev, fn) {
    (this.listeners[ev] ??= []).push(fn);
  },
  removeEventListener(ev, fn) {
    this.listeners[ev]
      = (this.listeners[ev] ?? []).filter((f) => f !== fn);
  },
  requestVideoFrameCallback(cb) { this.rvfc.push(cb); return 1; },
  play() { this.plays++; this.paused = false; return Promise.resolve(); },
  pause() { this.paused = true; },
  seeked() {
    for (const fn of [...(this.listeners.seeked ?? [])]) fn();
  },
  present(mediaTime) {
    for (const cb of this.rvfc.splice(0)) cb(0, { mediaTime });
  },
});

const makeVideo = () => {
  const src = new VideoFrameSource("p1", "asset1", 24, 1);
  const el = fakeEl();
  (src as unknown as { el: unknown }).el = el;
  (src as unknown as { readyP: Promise<void> }).readyP
    = Promise.resolve();
  return { src, el };
};

const makeSeg = () => {
  const src = new SegmentFrameSource("p1", "tl1", "seg1", 200, 24, 1);
  const el = fakeEl();
  (src as unknown as { el: unknown }).el = el;
  (src as unknown as { readyP: Promise<void> }).readyP
    = Promise.resolve();
  return { src, el };
};

describe("late `seeked` landings repaint (P-6)", () => {
  it("VideoFrameSource: a landing after the bound repaints, "
    + "then repaints again on the landing presentation", async () => {
    vi.useFakeTimers();
    try {
      const { src, el } = makeVideo();
      const repaints: string[] = [];
      src.latePresent = () => repaints.push("repaint");
      const p = src.frameAt(60, 60 / 24, 61 / 24, 7, () => true);
      // Fast-path bound + verify bound expire concurrently (~2s):
      // the unverified drawable returns and the late arm stays live.
      await vi.advanceTimersByTimeAsync(2100);
      const res = await p;
      expect(res.ok).toBe(true);
      expect(res.verified).toBe(false);
      expect(res.drawable).toBeTruthy();
      expect(repaints).toHaveLength(0);
      // The element's seek finally lands → the composite repaints.
      el.seeked();
      expect(repaints).toHaveLength(1);
      // The landing presentation itself repaints again (rVFC arm).
      el.present(2.51);
      expect(repaints).toHaveLength(2);
    } finally { vi.useRealTimers(); }
  });

  it("VideoFrameSource: a landing superseded by a newer seek "
    + "never repaints through the stale arm", async () => {
    vi.useFakeTimers();
    try {
      const { src, el } = makeVideo();
      const repaints: string[] = [];
      src.latePresent = () => repaints.push("repaint");
      const p1 = src.frameAt(60, 60 / 24, 61 / 24, 7, () => true);
      await vi.advanceTimersByTimeAsync(2100);
      await p1;
      const p2 = src.frameAt(90, 90 / 24, 91 / 24, 7, () => true);
      await vi.advanceTimersByTimeAsync(2100);
      await p2;
      el.seeked();
      // Only the newest seek's arm may repaint — the superseded
      // arm's seq guard blocks it.
      expect(repaints).toHaveLength(1);
    } finally { vi.useRealTimers(); }
  });

  it("VideoFrameSource: a stale generation's landing is guarded "
    + "out", async () => {
    vi.useFakeTimers();
    try {
      const { src, el } = makeVideo();
      const repaints: string[] = [];
      src.latePresent = () => repaints.push("repaint");
      let current = 7;
      const isCurrent = (g: number) => g === current;
      const p = src.frameAt(60, 60 / 24, 61 / 24, 7, isCurrent);
      await vi.advanceTimersByTimeAsync(2100);
      await p;
      current = 8;
      const p2 = src.frameAt(90, 90 / 24, 91 / 24, 8, isCurrent);
      await vi.advanceTimersByTimeAsync(2100);
      await p2;
      el.seeked();
      expect(repaints).toHaveLength(1);
    } finally { vi.useRealTimers(); }
  });

  it("SegmentFrameSource: identical late-landing repaint "
    + "contract", async () => {
    vi.useFakeTimers();
    try {
      const { src, el } = makeSeg();
      const repaints: string[] = [];
      src.latePresent = () => repaints.push("repaint");
      const p = src.frameAt(260, 7, () => true);
      await vi.advanceTimersByTimeAsync(2100);
      const res = await p;
      expect(res.ok).toBe(true);
      expect(res.verified).toBe(false);
      expect(repaints).toHaveLength(0);
      el.seeked();
      expect(repaints).toHaveLength(1);
      el.present(2.51);
      expect(repaints).toHaveLength(2);
    } finally { vi.useRealTimers(); }
  });

  it("fast seeks never arm the late path", async () => {
    vi.useFakeTimers();
    try {
      const { src, el } = makeVideo();
      const repaints: string[] = [];
      src.latePresent = () => repaints.push("repaint");
      const p = src.frameAt(60, 60 / 24, 61 / 24, 7, () => true);
      // `seeked` lands inside the bound, then the verify rVFC.
      await vi.advanceTimersByTimeAsync(0);
      el.seeked();
      await vi.advanceTimersByTimeAsync(0);
      el.present(60.5 / 24);
      await vi.advanceTimersByTimeAsync(10);
      const res = await p;
      expect(res.ok).toBe(true);
      expect(res.verified).toBe(true);
      expect(repaints).toHaveLength(0);
    } finally { vi.useRealTimers(); }
  });
});

/* P-6-E2 regression — bounded decode prewarm: warm() positions a
 * source near its upcoming target (no verification) and repeats
 * only for a materially different target; the pool accepts
 * caller-built sources inside the same cap. */
describe("bounded prewarm (E2-D)", () => {
  const flush = () => new Promise((r) => setTimeout(r, 0));

  it("VideoFrameSource.warm positions once per material target",
    async () => {
      const { src, el } = makeVideo();
      src.warm(2.0);
      await flush(); await flush(); await flush();
      expect(el.currentTime).toBe(2.0);
      el.currentTime = 9;                // someone else positioned it
      src.warm(2.0);                     // same target — no re-seek
      await flush(); await flush();
      expect(el.currentTime).toBe(9);
      src.warm(3.0);                     // material change — re-warm
      await flush(); await flush();
      expect(el.currentTime).toBe(3.0);
    });

  it("SegmentFrameSource.warm positions at the segment start",
    async () => {
      const { src, el } = makeSeg();
      src.warm();
      await flush(); await flush(); await flush();
      expect(el.currentTime).toBeCloseTo(0.5 / 24, 9);
      el.currentTime = 3;
      src.warm();                        // once per segment
      await flush(); await flush();
      expect(el.currentTime).toBe(3);
    });

  it("SourcePool.put inserts a caller-built source inside the cap",
    () => {
      const disposed: string[] = [];
      const mk = (id: string) =>
        ({ dispose: () => disposed.push(id) });
      const pool = new SourcePool(2, mk);
      pool.get("a"); pool.get("b");
      const s = mk("c");
      pool.put("c", s);
      expect(pool.peek("c")).toBe(s);
      expect(pool.size).toBe(2);         // cap evicted the LRU 'a'
      expect(pool.peek("a")).toBeUndefined();
      expect(disposed).toEqual(["a"]);
    });

  it("SourcePool.put disposes an un-stored source — an orphan's "
    + "prepare() must never park a zombie element", () => {
      const disposed: string[] = [];
      const mk = (id: string) =>
        ({ dispose: () => disposed.push(id) });
      const pool = new SourcePool(2, mk);
      pool.get("a");
      const s = mk("dup");
      pool.put("a", s);                  // 'a' already pooled → drop
      expect(pool.peek("a")).not.toBe(s);
      expect(disposed).toEqual(["dup"]);
    });
});

/* P-6-E2 regression — dispose() racing an in-flight prepare() must
 * not leave a live element behind: the zombie shares the clip's
 * testid, keeps decoding, and any drawable bound to it paints a
 * frozen frame while the replacement element plays (the held-idx-0
 * spans the WV2 harness measured). */
describe("dispose-during-prepare (E2)", () => {
  it("VideoFrameSource: a mid-prepare dispose aborts materialization",
    async () => {
      const before = document.querySelectorAll("video").length;
      const src = new VideoFrameSource("p1", "a-zomb", 24, 1);
      const p = src.prepare();
      src.dispose();                      // fetch await still pending
      await expect(p).rejects.toThrow(/disposed/);
      expect(src.element()).toBeNull();
      expect(document.querySelectorAll("video").length).toBe(before);
      await expect(src.prepare()).rejects.toThrow(/disposed/);
    });

  it("SegmentFrameSource: identical zombie-free contract",
    async () => {
      const before = document.querySelectorAll("video").length;
      const src = new SegmentFrameSource(
        "p1", "tl1", "seg-zomb", 200, 24, 1);
      const p = src.prepare();
      src.dispose();
      await expect(p).rejects.toThrow(/disposed/);
      expect(src.element()).toBeNull();
      expect(document.querySelectorAll("video").length).toBe(before);
    });

  it("warm() on a disposed source is a no-op", async () => {
    const before = document.querySelectorAll("video").length;
    const src = new VideoFrameSource("p1", "a-zomb2", 24, 1);
    src.dispose();
    src.warm(2.0);
    await new Promise((r) => setTimeout(r, 20));
    expect(document.querySelectorAll("video").length).toBe(before);
  });
});

/* P6-R R1-A — deterministic lifecycle/ownership surface: one pooled
 * identity = one owning generation, monotonic tokens, terminal
 * states that never resurrect. R1-B — the paint probe never reports
 * 'painted' for an element the DOM doesn't own. */
describe("R1-A/R1-B — lifecycle surface and presentation probe", () => {
  it("requested → preparing → disposed under a mid-prepare dispose",
    async () => {
      const src = new VideoFrameSource("p1", "a-lc", 24, 1);
      expect(src.lifecycle).toBe("requested");
      const p = src.prepare();
      expect(src.lifecycle).toBe("preparing");
      src.dispose();
      expect(src.lifecycle).toBe("disposed");
      await expect(p).rejects.toThrow(/disposed/);
      expect(src.lifecycle).toBe("disposed");
      /* no resurrection — a disposed source stays terminal */
      await expect(src.prepare()).rejects.toThrow(/disposed/);
      expect(src.lifecycle).toBe("disposed");
    });

  it("a ready element reports retained/active by its play state", () => {
    const { src, el } = makeVideo();
    (src as unknown as { settled: unknown }).settled = "ready";
    expect(src.lifecycle).toBe("retained");      // paused
    el.paused = false;
    expect(src.lifecycle).toBe("active");
  });

  it("ownership tokens are monotonic — each pooled identity is a fresh generation", () => {
    const a = new VideoFrameSource("p1", "a-o1", 24, 1);
    const b = new VideoFrameSource("p1", "a-o2", 24, 1);
    const s = new SegmentFrameSource("p1", "t", "s1", 0, 24, 1);
    const i = new ImageFrameSource("p1", "a-o3");
    expect(b.owner).toBeGreaterThan(a.owner);
    expect(s.owner).toBeGreaterThan(b.owner);
    expect(i.owner).toBeGreaterThan(s.owner);
  });

  it("ImageFrameSource lifecycle: requested → disposed", () => {
    const img = new ImageFrameSource("p1", "a-img");
    expect(img.lifecycle).toBe("requested");
    img.dispose();
    expect(img.lifecycle).toBe("disposed");
  });

  it("paintProbe is 'notready' for a detached element — an element the DOM doesn't own is never 'painted'", () => {
    const { src } = makeVideo();
    expect(src.paintProbe()).toBe("notready");
    const { src: s } = makeSeg();
    expect(s.paintProbe()).toBe("notready");
  });
});
