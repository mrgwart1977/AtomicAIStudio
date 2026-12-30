// P6-N — native frame source: verified identity, bounded sessions,
// forward-streak + playback-eager promotion, fallback honesty.
// fetch and ImageBitmap are stubbed; document.title is inert.
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../api/client", () => ({
  getBackendInfo: async () => ({ baseUrl: "http://b", token: "t" }),
}));

vi.stubGlobal("ImageData", class {
  width: number; height: number; data: Uint8ClampedArray;
  constructor(d: Uint8ClampedArray, w: number, h: number) {
    this.data = d; this.width = w; this.height = h;
  }
});
vi.stubGlobal("createImageBitmap",
  vi.fn(async () => ({ width: 4, height: 2, close() {} })));

import { NativeFrameSource } from "./nativeSource";

const BODY = (init?: RequestInit) =>
  JSON.parse(String(init?.body ?? "{}"));
const frameHeaders = (sf: number, extra: Record<string, string> = {}) =>
  ({ "X-NF-Source-Frame": String(sf), "X-NF-Width": "4",
    "X-NF-Height": "2", "X-NF-Elapsed-Ms": "3", ...extra });
const mkFrame = (sf: number, extra?: Record<string, string>) =>
  new Response(new Uint8Array(4 * 2 * 4), {
    status: 200, headers: frameHeaders(sf, extra) });

const mkFetch = (opts: { shift?: number; sessFloor?: number } = {}) =>
  vi.fn(async (url: string, init?: RequestInit) => {
    const b = BODY(init);
    if (url.endsWith("/native-frame")) {
      return mkFrame(b.source_frame + (opts.shift ?? 0));
    }
    if (url.endsWith("/native-sessions") && init?.method === "POST") {
      return new Response(JSON.stringify({ session_id: "s1" }),
        { status: 200 });
    }
    if (url.endsWith("/native-sessions/s1/frame")) {
      if (b.source_frame < (opts.sessFloor ?? 1)) {
        return new Response("backward", { status: 422 });
      }
      return mkFrame(b.source_frame, { "X-NF-Session": "s1" });
    }
    if (url.endsWith("/native-sessions/s1")) {
      return new Response(JSON.stringify({ closed: true }));
    }
    if (url.endsWith("/native-frame/cancel")) {
      return new Response("{}", { status: 200 });
    }
    return new Response("?", { status: 404 });
  });

const urls = (f: ReturnType<typeof mkFetch>) =>
  f.mock.calls.map((c) => `${c[1]?.method ?? "GET"} ${String(c[0])}`);
const cur = () => true;
const src = () => new NativeFrameSource("p1",
  { kind: "original", asset_id: "a1" }, 640, 360, 24, 1, "tl1", 7);
const frame = (s: NativeFrameSource, i: number, play = false) =>
  s.frameAt(i, 0, 0, 1, cur, i, play);
const tick = () => new Promise((r) => setTimeout(r, 0));

describe("NativeFrameSource", () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it("delivers verified identity; refuses a mismatched decode", async () => {
    vi.stubGlobal("fetch", mkFetch());
    const ok = await frame(src(), 5);
    expect(ok.ok && ok.verified && ok.drawable).toBeTruthy();

    vi.stubGlobal("fetch", mkFetch({ shift: 1 }));
    const bad = await frame(src(), 5);
    expect(bad.ok).toBe(false);
    expect(bad.verified).toBe(false);
    expect(bad.reason).toContain("identity");
  });

  it("playback request opens a session eagerly; later frames stream",
    async () => {
      const f = mkFetch();
      vi.stubGlobal("fetch", f);
      const s = src();
      const r0 = await frame(s, 0, true);
      expect(r0.ok).toBe(true);
      await frame(s, 1, true);
      const u = urls(f);
      // exactly one one-shot: the opening request; frame 1 streamed.
      expect(u.filter((x) => x.endsWith("/native-frame")).length)
        .toBe(1);
      expect(u.some((x) => x.endsWith("/native-sessions"))).toBe(true);
      expect(u.some((x) => x.includes("/native-sessions/s1/frame")))
        .toBe(true);
    });

  it("non-playback sequential streak promotes; backward resets",
    async () => {
      const f = mkFetch();
      vi.stubGlobal("fetch", f);
      const s = src();
      await frame(s, 10); await frame(s, 11); await frame(s, 12);
      await tick();
      expect(urls(f).some((x) => x.endsWith("/native-sessions")))
        .toBe(true);

      const f2 = mkFetch();
      vi.stubGlobal("fetch", f2);
      const s2 = src();
      await frame(s2, 10); await frame(s2, 4); await frame(s2, 3);
      await tick();
      expect(urls(f2).some((x) => x.endsWith("/native-sessions")))
        .toBe(false);
    });

  it("session refusal closes the session and falls back to one-shot",
    async () => {
      const f = mkFetch({ sessFloor: 6 });
      vi.stubGlobal("fetch", f);
      const s = src();
      await frame(s, 5, true);   // opens s1 anchored at 6
      await frame(s, 6, true);   // streams
      const r = await frame(s, 2, true); // backward — session refuses
      expect(r.ok).toBe(true);           // one-shot fallback delivered
      await vi.waitFor(() => {
        expect(urls(f).some((x) => x.startsWith("DELETE")
          && x.endsWith("/native-sessions/s1"))).toBe(true);
      });
      // fallback one-shot used the verified path for frame 2
      expect(r.drawable).toBeTruthy();
    });

  it("dispose closes a live session", async () => {
    const f = mkFetch();
    vi.stubGlobal("fetch", f);
    const s = src();
    await frame(s, 0, true);
    await tick();               // let the session open land
    s.dispose();
    await vi.waitFor(() => {    // DELETE is fire-and-forget
      expect(urls(f).some((x) => x.startsWith("DELETE")
        && x.endsWith("/native-sessions/s1"))).toBe(true);
    });
    const r = await frame(s, 2);
    expect(r.ok).toBe(false);
    expect(r.reason).toContain("disposed");
  });
});
