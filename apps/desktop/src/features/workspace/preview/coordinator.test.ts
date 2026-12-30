// AVEP-P1-I12 — coordinator: committed-revision binding, generation
// supersession, admission states, fidelity labels, disposal.
// DOM-free: frame sources are faked; the ctx is a recording canvas.
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  Asset, TimelineClip, TimelineDetail, TimelineTrack,
} from "../../../api/types";
import { PreviewCoordinator } from "./coordinator";
import type { Ctx2d } from "./compositor";
import { NativeFrameSource } from "./nativeSource";

const apiFetch = vi.fn();
vi.mock("../../../api/client", () => ({
  apiFetch: (...a: unknown[]) => apiFetch(...a),
  getBackendInfo: async () => ({ baseUrl: "http://b", token: "t" }),
}));

/* ── controllable frame sources ─────────────────────────────────── */
const st = vi.hoisted(() => ({
  frames: [] as { clipKind: string; idx: number }[],
  warmed: [] as unknown[][],
  disposed: 0,
  gate: null as Promise<void> | null,
  verifiedFlag: true,
  /* R1-B — injectable paint-probe result for the segment fakes. */
  probe: "painted" as "painted" | "blank" | "notready",
  probeById: {} as Record<string, "painted" | "blank" | "notready">,
}));

vi.mock("./frameSource", async (importOriginal) => {
  const m = await importOriginal<typeof import("./frameSource")>();
  class FakeVideo {
    /* P6-NQ — injectable element surface for the starvation-drift
     * tests: a plain object suffices (the drift check only reads
     * currentTime/seeking and calls pause() defensively). */
    el: { currentTime: number; seeking?: boolean;
          paused?: boolean } | null = null;
    constructor(
      readonly projectId: string, readonly assetId: string,
      readonly fpsNum: number, readonly fpsDen: number,
      readonly proxyId: string | null = null) {}
    get rep() { return this.proxyId ? "proxy" : "original"; }
    prepare() { return Promise.resolve(); }
    async frameAt(idx: number, _lo: number, _hi: number, gen: number,
      isCurrent: (g: number) => boolean) {
      st.frames.push({ clipKind: "video", idx });
      if (st.gate) await st.gate;
      if (!isCurrent(gen)) return { ok: false, verified: false,
        reason: "superseded" };
      return { ok: true, verified: st.verifiedFlag,
        drawable: { draw: {} as CanvasImageSource, w: 640, h: 360 } };
    }
    warm(t: number) { st.warmed.push(["video", this.assetId, t]); }
    current() { return { draw: {} as CanvasImageSource, w: 640, h: 360 }; }
    element() { return this.el; }
    paintProbe() { return st.probe; }
    dispose() { st.disposed++; }
  }
  class FakeImage {
    constructor(readonly projectId: string, readonly assetId: string) {}
    prepare() { return Promise.resolve(); }
    async frameAt() {
      st.frames.push({ clipKind: "image", idx: 0 });
      return { ok: true, verified: true,
        drawable: { draw: {} as CanvasImageSource, w: 320, h: 180 } };
    }
    warm() { st.warmed.push(["image", this.assetId]); }
    current() { return { draw: {} as CanvasImageSource, w: 320, h: 180 }; }
    dispose() { st.disposed++; }
  }
  /* P-4/P-5 — fake the segment source the same way: `el` is the
   * injectable element surface (currentTime → presented frame) the
   * repaint tests drive; frameAt records the decode request. */
  class FakeSegment {
    el: { videoWidth?: number; videoHeight?: number;
          currentTime: number; paused?: boolean } | null = null;
    constructor(
      readonly projectId: string, readonly timelineId: string,
      readonly rowId: string, readonly startFrame: number,
      readonly fpsNum: number, readonly fpsDen: number) {}
    async frameAt(idx: number, gen: number,
      isCurrent: (g: number) => boolean) {
      st.frames.push({ clipKind: "segment", idx });
      if (st.gate) await st.gate;
      if (!isCurrent(gen)) return { ok: false, verified: false,
        reason: "superseded" };
      return { ok: true, verified: st.verifiedFlag,
        drawable: { draw: {} as CanvasImageSource, w: 640, h: 360 } };
    }
    warm() { st.warmed.push(["segment", this.rowId]); }
    current() {
      return this.el
        ? { draw: {} as CanvasImageSource,
            w: this.el.videoWidth ?? 640,
            h: this.el.videoHeight ?? 360 }
        : null;
    }
    element() { return this.el; }
    paintProbe() { return st.probeById[this.rowId] ?? st.probe; }
    dispose() { st.disposed++; }
  }
  return { ...m,
    VideoFrameSource: FakeVideo, ImageFrameSource: FakeImage,
    SegmentFrameSource: FakeSegment,
    rvfcSupported: () => true };
});

/* P-5 — the coverage fetch is mockable per-test; the canonical
 * planner stays real (its mirror vectors live in hybridSelect.test).
 * Other client calls stay on the apiFetch mock. */
const fetchCoverage = vi.hoisted(() => vi.fn());
vi.mock("./hybridCoverage", async (importOriginal) => {
  const m = await importOriginal<typeof import("./hybridCoverage")>();
  return { ...m, fetchCoverage:
    (...a: unknown[]) => fetchCoverage(...a) };
});

/* ── fixtures ───────────────────────────────────────────────────── */
const TRACK = (id: string, over: Partial<TimelineTrack> = {}): TimelineTrack => ({
  id, project_id: "p", timeline_id: "t", kind: "video",
  name: id.toUpperCase(), position: 0,
  visible: true, locked: false, muted: false,
  gain_db: 0, solo: false,
  automation_json: "[]", automation_interp: "linear",
  created_at: "2026-01-01", ...over,
});
const CLIP = (id: string, over: Partial<TimelineClip> = {}): TimelineClip => ({
  id, project_id: "p", timeline_id: "t", track_id: "v1",
  start_frames: 0, position: 0,
  source_asset_id: "a", source_version_id: "v",
  source_sha256: "ab".repeat(32),
  in_frame: 0, out_frame: 72,
  src_frames: 72, src_fps_num: 24, src_fps_den: 1,
  src_duration_s: 3, src_has_audio: true, gain_db: 0,
  fade_in_units: 0, fade_in_curve: "linear",
  fade_out_units: 0, fade_out_curve: "linear",
  automation_json: "[]",
  shot_id: null, scene_id: null,
  created_at: "2026-01-01", ...over,
});
const DETAIL = (over: Partial<TimelineDetail> = {}): TimelineDetail => ({
  id: "t", project_id: "p", name: "Cut", description: "",
  fps_num: 24, fps_den: 1, status: "active", revision: 3,
  created_at: "2026-01-01", updated_at: "2026-01-01",
  tracks: [TRACK("v1")],
  clips: [CLIP("c0")],
  crossfades: [],
  total_duration_s: 3,
  undo_label: null, redo_label: null,
  ...over,
});
const ASSET = (over: Partial<Asset> = {}): Asset => ({
  id: "a", project_id: "p", kind: "video",
  name: "clip.mp4", byte_size: 1_000_000, sha256: "ab".repeat(32),
  media_json: { probe: { ok: true, codec: "h264",
    width: 640, height: 360, fps: 24, frames: 72, vfr: false } },
  created_at: "2026-01-01", ...over,
} as Asset);

function recCtx() {
  const calls: unknown[][] = [];
  const ctx: Ctx2d & { calls: unknown[][] } = {
    calls,
    save: () => calls.push(["save"]),
    restore: () => calls.push(["restore"]),
    transform: (...a: number[]) => calls.push(["transform", ...a]),
    drawImage: (...a: unknown[]) => calls.push(["drawImage", ...a]),
    fillRect: (...a: number[]) => calls.push(["fillRect", ...a]),
    globalAlpha: 1, fillStyle: "#000",
    canvas: { width: 640, height: 360 },
  };
  return ctx;
}

const defer = () => {
  let res!: () => void;
  const p = new Promise<void>((r) => { res = r; });
  return { p, res };
};

beforeEach(() => {
  st.frames.length = 0; st.warmed.length = 0;
  st.disposed = 0; st.gate = null;
  st.verifiedFlag = true; st.probe = "painted";
  st.probeById = {};
  apiFetch.mockReset();
  apiFetch.mockResolvedValue({ items: [ASSET()], total: 1 });
  // P-5 — default: no coverage map → the legacy P-4 path applies
  // (explicit rendered toggle + per-clip proxy select) unchanged.
  fetchCoverage.mockReset();
  fetchCoverage.mockResolvedValue(null);
});

describe("PreviewCoordinator", () => {
  it("attaches ready with the interactive fidelity label", async () => {
    const states: string[] = [];
    const c = new PreviewCoordinator({ onState: (s) => states.push(s) });
    await c.attach(recCtx(), DETAIL(), "p");
    expect(c.state).toBe("ready");
    expect(c.fidelity).toBe("interactive — approximate");
    expect(c.canvasSize).toEqual({ w: 640, h: 360 });
    expect(states).toEqual(["loading", "ready"]);
  });

  it("P-3 — proxy refresh/profile switch mid-attach must not strand it",
    async () => {
      // refreshProxies/setSourceProfile bump the request generation to
      // supersede decodes; an in-flight attach has its own generation —
      // a mid-flight bump must not leave the state stuck 'loading'.
      const ctx = recCtx();
      const c = new PreviewCoordinator();
      let release!: () => void;
      const gate = new Promise<void>((r) => { release = r; });
      apiFetch.mockImplementation(async () => {
        await gate;
        return { items: [ASSET()], total: 1 };
      });
      const pending = c.attach(ctx, DETAIL(), "p");
      await c.refreshProxies([{
        id: "px1", asset_id: "a",
        source_version_id: "v", source_sha256: "ab".repeat(32),
        profile: "p540", fingerprint: "f", status: "ready",
        proxy_sha256: "cd".repeat(32), byte_size: 1,
        width: 640, height: 360, fps: "24/1",
        duration_s: 3, codec: "h264", frames: 72,
        job_id: null, error: null, contract: {},
        file_url: "/api/projects/p/proxies/px1/file",
        created_at: "2026-01-01", updated_at: "2026-01-01",
      }]);
      c.setSourceProfile("p540");
      release();
      await pending;
      expect(c.state).toBe("ready");
    });

  it("requestFrame decodes and paints the mapped source frame", async () => {
    const ctx = recCtx();
    const c = new PreviewCoordinator();
    await c.attach(ctx, DETAIL(), "p");
    expect(await c.requestFrame(5)).toBe(5);
    expect(st.frames).toEqual([{ clipKind: "video", idx: 5 }]);
    expect(ctx.calls.some((x) => x[0] === "drawImage")).toBe(true);
    expect(c.currentOps[0].clipId).toBe("c0");
  });

  it("latest request wins — a superseded request never paints", async () => {
    const ctx = recCtx();
    const c = new PreviewCoordinator();
    await c.attach(ctx, DETAIL(), "p");
    const g = defer(); st.gate = g.p;
    const slow = c.requestFrame(2);
    const fast = c.requestFrame(9);
    g.res();
    expect(await slow).toBeNull();
    expect(await fast).toBe(9);
    // the stale request's decode result was dropped — only the final
    // frame's draw landed after release
    const lastDraw = ctx.calls.filter((x) => x[0] === "drawImage")
      .at(-1);
    expect(lastDraw).toBeTruthy();
    expect(c.currentOps[0].frameIdx).toBe(9);
  });

  it("rejects work once the committed revision moves (stale)", async () => {
    const states: string[] = [];
    const c = new PreviewCoordinator({ onState: (s) => states.push(s) });
    const d = DETAIL();
    await c.attach(recCtx(), d, "p");
    d.revision = 4;
    expect(await c.requestFrame(1)).toBeNull();
    expect(c.state).toBe("stale");
  });

  it("refused clips paint explicit placeholders; state 'degraded'", async () => {
    apiFetch.mockResolvedValue({ items: [], total: 0 }); // asset missing
    const ctx = recCtx();
    const c = new PreviewCoordinator();
    await c.attach(ctx, DETAIL(), "p");
    expect(c.state).toBe("degraded");
    expect(await c.requestFrame(0)).toBe(0);
    expect(c.currentOps[0].kind).toBe("refused");
    // no decode happened — the refused clip draws a placeholder
    expect(st.frames).toEqual([]);
  });

  it("unqualified timeline rate → 'unavailable', frames refused", async () => {
    const diags: string[] = [];
    const c = new PreviewCoordinator(
      { onDiagnostics: (d) => diags.push(...d) });
    await c.attach(recCtx(), DETAIL({ fps_num: 25 }), "p");
    expect(c.state).toBe("unavailable");
    expect(diags.join(" ")).toContain("25/1");
    expect(await c.requestFrame(0)).toBeNull();
  });

  it("audio-only timelines report schematic fidelity", async () => {
    const c = new PreviewCoordinator();
    const d = DETAIL({
      tracks: [TRACK("a1", { kind: "audio" })],
      clips: [CLIP("c0", { track_id: "a1" })],
    });
    await c.attach(recCtx(), d, "p");
    expect(c.fidelity).toBe("schematic");
    expect(c.state).toBe("ready");
  });

  it("unverified frame mapping downgrades the fidelity label", async () => {
    st.verifiedFlag = false;
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    await c.requestFrame(0);
    expect(c.fidelity)
      .toBe("interactive — approximate (unverified frame mapping)");
  });

  it("dispose releases sources and refuses further work", async () => {
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    await c.requestFrame(0); // materialize a source
    c.dispose();
    expect(st.disposed).toBe(1);
    expect(c.state).toBe("idle");
    expect(await c.requestFrame(0)).toBeNull();
  });

  it("P-4 — repaintPresented reports the element's actual presented index; a held repaint claims nothing", async () => {
    const { SegmentFrameSource } = await import("./frameSource");
    const presented: number[] = [];
    const c = new PreviewCoordinator(
      { onPresented: (n) => presented.push(n) });
    await c.attach(recCtx(), DETAIL(), "p");
    c.setRenderedMode(true);
    const seg = {
      id: "seg1", timeline_id: "t", timeline_revision: 3,
      edl_sha256: "e".repeat(64), start_frame: 0, end_frame: 48,
      fps_num: 24, fps_den: 1, profile: "p720",
      fingerprint: "f".repeat(64), status: "ready",
      segment_sha256: "cd".repeat(32), byte_size: 1000,
      width: 640, height: 360, fps: "24/1", duration_s: 2,
      codec: "h264", frames: 48, job_id: null, error: null,
      contract: {},
      file_url: "/api/projects/p/timelines/t/preview-segments/seg1/file",
      created_at: "2026-01-01", updated_at: "2026-01-01",
    };
    await c.refreshSegments([seg]);
    expect(c.segmentFor(10)?.id).toBe("seg1");

    const src = (c as unknown as {
      segSources: { get(id: string): SegmentFrameSource };
    }).segSources.get("seg1");
    // the element presents tl frame 12 while frame 10 was requested —
    // the reported identity is the presented truth, not the request
    (src as unknown as { el: unknown }).el = {
      videoWidth: 640, videoHeight: 360, currentTime: 12 / 24 };
    expect(c.repaintPresented(10)).toBe(12);
    expect(presented).toEqual([12]);
    // decode gap: current() yields nothing → the held drawable paints
    // but no fresh presentation is claimed
    (src as unknown as { el: unknown }).el = null;
    expect(c.repaintPresented(11)).toBeNull();
    expect(presented).toEqual([12]);
    // and the held paint stays held until the element decodes again —
    // an updated element reports its own presented index
    (src as unknown as { el: unknown }).el = {
      videoWidth: 640, videoHeight: 360, currentTime: 11 / 24 };
    expect(c.repaintPresented(11)).toBe(11);
    expect(presented).toEqual([12, 11]);
  });

  it("R1-B — a playing element that presents but never paints is excluded after a bounded miss window", async () => {
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    c.setRenderedMode(true);
    await c.refreshSegments([SEG()]);
    const src = (c as unknown as {
      segSources: { get(id: string): { el: unknown } };
    }).segSources.get("seg1");
    (src as { el: unknown }).el = {
      videoWidth: 640, videoHeight: 360,
      currentTime: 10 / 24, paused: false };
    st.probe = "blank";
    /* The drawable still paints during the miss window (a bounded
     * grace, not an unbounded loop) — the 6th consecutive blank
     * probe excludes the row. */
    for (let i = 0; i < 5; i++) {
      expect(c.repaintPresented(10)).toBe(10);
    }
    expect(c.segmentFor(10)?.id).toBe("seg1");
    expect(c.repaintPresented(10)).toBeNull();
    expect(c.segmentFor(10)).toBeNull();
    /* Exclusion sticks for the session — the broken row is never
     * re-adopted (bounded recovery, not a retry loop). */
    st.probe = "painted";
    expect(c.segmentFor(10)).toBeNull();
    expect(c.repaintPresented(10)).toBeNull();
  });

  it("R1-B — a verified seek whose bitmap never lands excludes the row; honest unavailable replaces silent black", async () => {
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    c.setRenderedMode(true);
    await c.refreshSegments([SEG()]);
    st.probe = "blank";
    // frameAt resolves ok+verified, then the probe shows the element
    // never delivers a readable frame — excluded, and the composite
    // path declares the required representation unavailable.
    expect(await c.requestFrame(10)).toBe(10);
    expect(c.segmentFor(10)).toBeNull();
    expect(c.fidelity).toBe("unavailable — requires rendered preview");
  });
});

/* ── P-5 — unified hybrid decisions through the coordinator ─────── */
const SEG = (over: Record<string, unknown> = {}) => ({
  id: "seg1", timeline_id: "t", timeline_revision: 3,
  edl_sha256: "e".repeat(64), start_frame: 0, end_frame: 48,
  fps_num: 24, fps_den: 1, profile: "p720",
  fingerprint: "f".repeat(64), status: "ready",
  segment_sha256: "cd".repeat(32), byte_size: 1000,
  width: 640, height: 360, fps: "24/1", duration_s: 2,
  codec: "h264", frames: 48, job_id: null, error: null,
  contract: {},
  file_url: "/api/projects/p/timelines/t/preview-segments/seg1/file",
  created_at: "2026-01-01", updated_at: "2026-01-01",
  ...over,
});

const IV = (over: Record<string, unknown> = {}) => ({
  start: 0, end: 96, requires_rendered: false, reasons: [] as string[],
  original: "eligible", proxy: "missing", rendered: "missing",
  visual_clips: 1, ...over,
});

const COV = (ivs: Record<string, unknown>[]) => ({
  recipe: "atomic-hybrid-preview/v1", project_id: "p",
  timeline_id: "t", revision: 3, edl_sha256: "e".repeat(64),
  fps_num: 24, fps_den: 1, profile: "p720",
  modes: ["auto", "original", "proxy", "rendered"],
  default_mode: "auto", default_profile: "p720",
  intervals: ivs,
  limits: { max_segment_frames: 512, max_queued_jobs: 8,
    max_pending_frames: 2048, max_request_bytes: 8_388_608,
    aggregate_cap_bytes: 0, reserve_bytes: 0,
    prefetch_lookahead_frames: 512, max_auto_requests: 2,
    prefetch_strategies: ["adaptive", "fixed", "off"],
    default_preparation_strategy: "adaptive",
    prefetch_back_margin_frames: 128,
    preparation_directions: ["forward", "reverse", "paused"] },
});

describe("P-5 — hybrid coverage decisions", () => {
  it("auto: a rendered-required uncovered frame is honestly unavailable — composite still paints, never silently approximated", async () => {
    fetchCoverage.mockResolvedValue(COV([IV({
      requires_rendered: true, reasons: ["enabled virtual camera"],
      original: "ineligible", proxy: "n/a" })]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    expect(c.mode).toBe("auto");
    expect(c.sourceFor(5).source).toBe("unavailable");
    expect(c.sourceFor(5).reason).toContain("virtual camera");
    expect(await c.requestFrame(5)).toBe(5);   // composite paints
    expect(c.fidelity).toBe("unavailable — requires rendered preview");
    // no segment decode was attempted
    expect(st.frames.some((f) => f.clipKind === "segment")).toBe(false);
  });

  it("auto: verified rendered coverage serves through the segment path", async () => {
    fetchCoverage.mockResolvedValue(COV([IV({ rendered: "ready" })]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    await c.refreshSegments([SEG()]);
    expect(c.sourceFor(10).source).toBe("rendered");
    expect(await c.requestFrame(10)).toBe(10);
    expect(st.frames).toContainEqual({ clipKind: "segment", idx: 10 });
    expect(c.fidelity).toBe("rendered segment — engine-qualified");
  });

  it("R1-B — a verified-but-nonpainting bound-profile cover falls back to the alternate-profile row", async () => {
    fetchCoverage.mockResolvedValue(COV([IV({ rendered: "ready" })]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    const s1 = SEG({ id: "seg-hi", profile: "p720",
      file_url: "/api/projects/p/timelines/t/preview-segments/seg-hi/file" });
    const s2 = SEG({ id: "seg-lo", profile: "p540",
      file_url: "/api/projects/p/timelines/t/preview-segments/seg-lo/file" });
    await c.refreshSegments([s1, s2]);
    /* The p720 row's verified frame never reaches the canvas — the
     * coordinator excludes it and serves the p540 cover of the same
     * span (the profile contract relaxes ONLY for a presentation-
     * broken row, never for a missing one). */
    st.probeById = { "seg-hi": "blank" };
    expect(c.segmentFor(10)?.id).toBe("seg-hi");
    expect(await c.requestFrame(10)).toBe(10);
    expect(c.segmentFor(10)?.id).toBe("seg-lo");
    expect(c.fidelity).toBe("rendered segment — engine-qualified");
    // and the exclusion holds — no re-adoption of the broken row
    expect(c.segmentFor(10)?.id).toBe("seg-lo");
  });

  it("auto: rendered-required coverage appears after a refresh — the latch upgrades immediately", async () => {
    fetchCoverage.mockResolvedValue(COV([IV({
      requires_rendered: true, reasons: ["cam"],
      original: "ineligible", proxy: "n/a" })]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    expect(c.sourceFor(10).source).toBe("unavailable");
    // coverage + segments land: upgrade to the verified source
    fetchCoverage.mockResolvedValue(COV([IV({
      requires_rendered: true, reasons: ["cam"],
      original: "ineligible", proxy: "n/a", rendered: "ready" })]));
    await c.refreshCoverage();
    await c.refreshSegments([SEG()]);
    expect(c.sourceFor(10).source).toBe("rendered");
  });

  it("proxy decision: the interactive composite keeps the honest approximate label", async () => {
    fetchCoverage.mockResolvedValue(COV([IV({ proxy: "ready" })]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    expect(c.sourceFor(5).source).toBe("proxy");
    expect(await c.requestFrame(5)).toBe(5);
    expect(c.fidelity).toBe("interactive — approximate");
    // the segment path never engaged
    expect(st.frames.some((f) => f.clipKind === "segment")).toBe(false);
  });

  it("original mode never serves proxy or rendered rows", async () => {
    fetchCoverage.mockResolvedValue(COV([IV({
      proxy: "ready", rendered: "ready" })]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    c.setMode("original");
    await c.refreshSegments([SEG()]);
    expect(c.sourceFor(5).source).toBe("original");
    expect(await c.requestFrame(5)).toBe(5);
    expect(st.frames).toContainEqual({ clipKind: "video", idx: 5 });
    expect(st.frames.some((f) => f.clipKind === "segment")).toBe(false);
  });

  it("bounded prefetch never issues the same governed request twice "
    + "before its row lands (concurrent refresh-event dedupe)",
    async () => {
      fetchCoverage.mockResolvedValue(COV([IV({
        requires_rendered: true, reasons: ["spatial"],
        original: "ineligible", proxy: "n/a" })]));
      const c = new PreviewCoordinator();
      await c.attach(recCtx(), DETAIL(), "p");
      const issued: [number, number][] = [];
      const req = (s: number, e: number) =>
        Promise.resolve(issued.push([s, e]));
      c.maybePrefetch(10, req);          // attach event
      c.maybePrefetch(10, req);          // racing refresh event — same plan
      c.maybePrefetch(12, req);          // shifted playhead → overlapping req
      expect(issued).toHaveLength(1);
      // once a covering row is observed the issued key prunes; with
      // coverage re-fetched as ready the plan is empty — no re-issue
      await c.refreshSegments(
        [SEG({ start_frame: 10, end_frame: 96, status: "generating" })]);
      fetchCoverage.mockResolvedValue(COV([IV({
        requires_rendered: true, reasons: ["spatial"],
        original: "ineligible", proxy: "n/a", rendered: "ready" })]));
      await c.refreshCoverage();
      c.maybePrefetch(10, req);
      expect(issued).toHaveLength(1);
    });

  it("no coverage map → the legacy explicit-rendered path is untouched", async () => {
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    expect(c.coverageDoc).toBeNull();
    c.setRenderedMode(true);
    await c.refreshSegments([SEG()]);
    expect(c.segmentFor(10)?.id).toBe("seg1");
  });
});

describe("P-6 — adaptive preparation", () => {
  it("paused playhead prepares the bounded back margin + forward lookahead", async () => {
    fetchCoverage.mockResolvedValue(COV([
      IV({ start: 0, end: 96, requires_rendered: true,
        reasons: ["spatial"], original: "ineligible", proxy: "n/a" }),
      IV({ start: 96, end: 400, requires_rendered: true,
        reasons: ["spatial"], original: "ineligible", proxy: "n/a" }),
    ]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    const issued: [number, number][] = [];
    const req = (s: number, e: number) =>
      Promise.resolve(issued.push([s, e]));
    c.maybePrefetch(60, req, 0);
    // paused window [max(0,60-128), 60+512] → playhead interval first
    // (whole interval in the back margin), then ascending.
    expect(issued).toEqual([[0, 96], [96, 400]]);
    const st = c.preparationStatus();
    expect(st.issued).toBe(2);
    expect(st.strategy).toBe("adaptive");
    expect(st.issuedRequests).toEqual(["0-96", "96-400"]);
    expect(st.issuedJobs).toEqual([]);
  });

  it("reverse direction plans behind the playhead; obsolete forward requests cancel through the governed job path", async () => {
    fetchCoverage.mockResolvedValue(COV([
      IV({ start: 0, end: 96, requires_rendered: true,
        reasons: ["spatial"], original: "ineligible", proxy: "n/a" }),
      IV({ start: 96, end: 500, requires_rendered: true,
        reasons: ["spatial"], original: "ineligible", proxy: "n/a" }),
    ]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    const issued: [number, number][] = [];
    const req = (s: number, e: number) =>
      Promise.resolve(issued.push([s, e]));
    // Forward play at 300: window [300, 812] → issues [300,500].
    c.maybePrefetch(300, req, +1);
    expect(issued).toEqual([[300, 500]]);
    // Its generating row lands → job association recorded, key prunes.
    apiFetch.mockClear();
    await c.refreshSegments([SEG({
      start_frame: 300, end_frame: 500, status: "generating",
      job_id: "job-1" })]);
    // Reverse scrub to 200: window [0,200) — the issued request is
    // wholly outside → governed cancel, key dropped.
    c.maybePrefetch(200, req, -1);
    expect(apiFetch).toHaveBeenCalledWith("/api/jobs/job-1/cancel",
      { method: "POST" });
    // Reverse plan: playhead interval [96,500) ∩ [0,200) → [96,200]
    // sliced at the window's high end.
    expect(issued).toContainEqual([96, 200]);
    // the cancelled key is gone — a later paused invocation at 200
    // does not re-cancel.
    apiFetch.mockClear();
    c.maybePrefetch(200, req, 0);
    expect(apiFetch).not.toHaveBeenCalledWith("/api/jobs/job-1/cancel",
      { method: "POST" });
  });

  it("cancelPreparation cancels issued jobs and clears state — manual renders untouched", async () => {
    fetchCoverage.mockResolvedValue(COV([IV({
      requires_rendered: true, reasons: ["spatial"],
      original: "ineligible", proxy: "n/a" })]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    const req = () => Promise.resolve();
    c.maybePrefetch(10, req, +1);      // issues [10,96]
    await c.refreshSegments([SEG({
      start_frame: 10, end_frame: 96, status: "generating",
      job_id: "job-c" })]);
    expect(c.preparationStatus().issued).toBe(1);
    expect(c.preparationStatus().issuedJobs).toEqual(["job-c"]);
    apiFetch.mockClear();
    c.cancelPreparation();
    expect(apiFetch).toHaveBeenCalledWith("/api/jobs/job-c/cancel",
      { method: "POST" });
    const st = c.preparationStatus();
    expect(st.issued).toBe(0);
    expect(st.issuedRequests).toEqual([]);
    expect(st.issuedJobs).toEqual([]);
    expect(st.generatingRows).toBe(1);  // the ROW is honest — not erased
    // a manual render row for the same interval has no job association
    // here — only coordinator-issued requests are tracked.
  });

  it("strategy 'off' plans nothing; 'fixed' uses the forward-only window", async () => {
    fetchCoverage.mockResolvedValue(COV([IV({
      start: 0, end: 500, requires_rendered: true,
      reasons: ["spatial"], original: "ineligible", proxy: "n/a" })]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    const issued: [number, number][] = [];
    const req = (s: number, e: number) =>
      Promise.resolve(issued.push([s, e]));
    c.setPreparationStrategy("off");
    c.maybePrefetch(100, req, 0);
    expect(issued).toEqual([]);
    expect(c.preparationStatus().strategy).toBe("off");
    c.setPreparationStrategy("fixed");
    c.maybePrefetch(100, req, 0);
    // fixed = the P-5 forward window — no back margin.
    expect(issued).toEqual([[100, 500]]);
  });

  it("preparationStatus counts generating rows + frames at the active quality only", async () => {
    fetchCoverage.mockResolvedValue(COV([IV({
      requires_rendered: true, reasons: ["spatial"],
      original: "ineligible", proxy: "n/a" })]));
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    await c.refreshSegments([
      SEG({ id: "g1", start_frame: 0, end_frame: 48,
        status: "generating", profile: "p720" }),
      SEG({ id: "g2", start_frame: 48, end_frame: 96,
        status: "generating", profile: "p540" }),   // other quality
      SEG({ id: "g3", start_frame: 96, end_frame: 120,
        status: "ready" }),                          // not generating
    ]);
    const st = c.preparationStatus();
    expect(st.generatingRows).toBe(1);
    expect(st.generatingFrames).toBe(48);
  });
});

/* ── P-6-E2 — bounded decode prewarm ────────────────────────────── */
describe("prewarmAhead — bounded source preparation", () => {
  it("materializes the horizon clip's source once, at its mapped "
    + "position", async () => {
    const c = new PreviewCoordinator();
    const d = DETAIL({ clips: [
      CLIP("c0", { out_frame: 72, src_frames: 72 }),
      CLIP("c1", { start_frames: 72, in_frame: 0,
        out_frame: 72, src_frames: 72 }),
    ] });
    await c.attach(recCtx(), d, "p");
    c.prewarmAhead(24, 48);            // horizon lands inside c1
    const pool = (c as unknown as {
      pool: { peek(id: string): unknown } }).pool;
    expect(pool.peek("c1")).toBeTruthy();
    expect(st.warmed).toEqual([["video", "a", expect.any(Number)]]);
    c.prewarmAhead(24, 48);            // idempotent — already pooled
    expect(st.warmed).toHaveLength(1);
  });

  it("a future clip warms at its ENTRY position, not the horizon "
    + "frame — the boundary seek must not re-travel", async () => {
    const c = new PreviewCoordinator();
    const d = DETAIL({ clips: [
      CLIP("c0", { out_frame: 72, src_frames: 72 }),
      CLIP("c1", { start_frames: 72, in_frame: 12,
        out_frame: 72, src_frames: 72 }),
    ] });
    await c.attach(recCtx(), d, "p");
    c.prewarmAhead(24, 48);            // horizon = c1's first frame
    // c1 enters at src frame 12 → mid-frame seek target 12.5/24.
    expect(st.warmed).toEqual([["video", "a", 12.5 / 24]]);
  });

  it("segment prewarm evicts a strictly-past row at cap, never a "
    + "live or future one", async () => {
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    c.setRenderedMode(true);
    const rows = [40, 80, 120, 160].map((s, i) =>
      SEG({ id: `s${i}`, start_frame: s, end_frame: s + 40 }));
    rows.push(SEG({ id: "s4", start_frame: 500, end_frame: 540 }));
    await c.refreshSegments(rows);
    // Fill all four seg slots: each call warms the next future row.
    for (const r of rows.slice(0, 4)) {
      c.prewarmAhead(r.start_frame - 24, 48);
    }
    const seg = (c as unknown as {
      segSources: { peek(id: string): unknown; size: number } })
      .segSources;
    expect(seg.size).toBe(4);
    st.warmed.length = 0;
    /* Playhead at 460: rows s0–s3 are strictly past; s4 is 40
     * ahead — past eviction frees a slot for it. */
    c.prewarmAhead(460, 48);
    expect(seg.peek("s4")).toBeTruthy();
    expect(st.warmed).toEqual([["segment", "s4"]]);
    expect(seg.size).toBe(4);          // cap still honored
    expect(seg.peek("s0")).toBeUndefined();    // the oldest past row went
    /* Skip path: a full pool with NO strictly-past row refuses —
     * k4 sits inside a 420f horizon but every pooled row is
     * live-or-future at n=100. */
    const c2 = new PreviewCoordinator();
    await c2.attach(recCtx(), DETAIL(), "p");
    c2.setRenderedMode(true);
    await c2.refreshSegments([
      SEG({ id: "k0", start_frame: 80, end_frame: 120 }),
      SEG({ id: "k1", start_frame: 120, end_frame: 160 }),
      SEG({ id: "k2", start_frame: 160, end_frame: 200 }),
      SEG({ id: "k3", start_frame: 200, end_frame: 240 }),
      SEG({ id: "k4", start_frame: 500, end_frame: 540 })]);
    for (const s of [80, 120, 160, 200]) {
      c2.prewarmAhead(s - 24, 48);
    }
    const seg2 = (c2 as unknown as {
      segSources: { peek(id: string): unknown; size: number } })
      .segSources;
    expect(seg2.size).toBe(4);
    st.warmed.length = 0;
    c2.prewarmAhead(100, 420);         // k4 in horizon; no past row
    expect(seg2.peek("k4")).toBeUndefined();   // skipped — no eviction
    expect(st.warmed.filter((w) => w[1] === "k4")).toEqual([]);
  });

  it("warms the next covering segment row inside the horizon only",
    async () => {
    const c = new PreviewCoordinator();
    await c.attach(recCtx(), DETAIL(), "p");
    c.setRenderedMode(true);
    await c.refreshSegments([
      SEG({ id: "s1", start_frame: 40, end_frame: 80 }),
      SEG({ id: "s2", start_frame: 400, end_frame: 440 }),
    ]);
    c.prewarmAhead(0, 48);             // s1 inside, s2 outside
    expect(st.warmed).toEqual([["segment", "s1"]]);
  });

  it("never exceeds the pool cap — full pools skip instead of "
    + "evicting a live decoder", async () => {
    const c = new PreviewCoordinator();
    const clips = ["c0", "c1", "c2", "c3", "c4", "c5"].map((id, i) =>
      CLIP(id, { start_frames: i * 72, in_frame: 0, out_frame: 72,
        src_frames: 72 }));
    const d = DETAIL({ clips: [
      ...clips,
      CLIP("cN", { start_frames: 432, in_frame: 0, out_frame: 72,
        src_frames: 72 })] });
    await c.attach(recCtx(), d, "p");
    // fill the pool to the cap with distinct clip sources
    const pool = (c as unknown as {
      pool: { peek(id: string): unknown; size: number } }).pool;
    await c.requestFrame(0);           // c0
    await c.requestFrame(72);          // c1
    await c.requestFrame(144);         // c2
    await c.requestFrame(216);         // c3
    await c.requestFrame(288);         // c4
    await c.requestFrame(360);         // c5 — pool at cap (6)
    expect(pool.size).toBe(6);
    st.warmed.length = 0;
    c.prewarmAhead(384, 48);           // horizon lands inside cN
    expect(pool.peek("cN")).toBeUndefined();   // skipped, not evicted
    expect(st.warmed).toEqual([]);
    expect(pool.size).toBe(6);
  });
});

/* ── P6-NQ — assist starvation escalation ────────────────────────
 * The demonstrated defect class: a starved element 'painted' yet
 * presenting stale/unverified content — the luma probe cannot see
 * it. Under assist the clip escalates to verified native delivery
 * (sticky), displacing the pooled element source. */
describe("P6-NQ — assist starvation escalation", () => {
  const natFetch = () => vi.fn(async (url: string,
      init?: RequestInit) => {
    const b = JSON.parse(String(init?.body ?? "{}"));
    if (url.endsWith("/native-frame")) {
      return new Response(new Uint8Array(4 * 2 * 4), { status: 200,
        headers: { "X-NF-Source-Frame": String(b.source_frame),
          "X-NF-Width": "4", "X-NF-Height": "2",
          "X-NF-Elapsed-Ms": "3" } });
    }
    if (url.endsWith("/native-sessions") && init?.method === "POST") {
      return new Response(JSON.stringify({ session_id: "s1" }),
        { status: 200 });
    }
    if (url.includes("/native-sessions/s1/frame")) {
      return new Response(new Uint8Array(4 * 2 * 4), { status: 200,
        headers: { "X-NF-Source-Frame": String(b.source_frame),
          "X-NF-Width": "4", "X-NF-Height": "2",
          "X-NF-Elapsed-Ms": "3", "X-NF-Session": "s1" } });
    }
    if (url.includes("/native-sessions/s1")) {
      return new Response(JSON.stringify({ closed: true }));
    }
    return new Response("{}", { status: 200 });
  });
  const stubNative = () => {
    vi.stubGlobal("ImageData", class {
      width: number; height: number; data: Uint8ClampedArray;
      constructor(d: Uint8ClampedArray, w: number, h: number) {
        this.data = d; this.width = w; this.height = h;
      }
    });
    vi.stubGlobal("createImageBitmap",
      vi.fn(async () => ({ width: 4, height: 2, close() {} })));
    vi.stubGlobal("fetch", natFetch());
  };
  const poolOf = (c: PreviewCoordinator) =>
    (c as unknown as {
      pool: { peek(id: string): unknown } }).pool;

  it("an unverified element result escalates to verified native "
    + "delivery and displaces the pooled element source", async () => {
    stubNative();
    const ctx = recCtx();
    const c = new PreviewCoordinator();
    await c.attach(ctx, DETAIL(), "p");
    c.setNativeMode("assist");
    st.verifiedFlag = false;             // element returns, identity unproven
    expect(await c.requestFrame(5)).toBe(5);
    expect(poolOf(c).peek("c0")).toBeInstanceOf(NativeFrameSource);
    expect(c.decodePaths()["c0"]).toBe("native");
    expect(st.disposed).toBeGreaterThan(0); // starved element evicted
    expect(ctx.calls.some((x) => x[0] === "drawImage")).toBe(true);
  });

  it("a playing element seconds off the clock escalates "
    + "mid-playback (sticky)", async () => {
    stubNative();
    const ctx = recCtx();
    const c = new PreviewCoordinator();
    await c.attach(ctx, DETAIL(), "p");
    c.setNativeMode("assist");
    expect(await c.requestFrame(5)).toBe(5);
    // The pooled element is ~10s off its required position — the
    // starvation signature the luma probe cannot see.
    const src = poolOf(c).peek("c0") as {
      el: { currentTime: number } | null };
    src.el = { currentTime: 10 };
    for (let i = 0; i < 5; i++) c.repaintPresented(5);
    expect(poolOf(c).peek("c0")).not.toBeInstanceOf(NativeFrameSource);
    c.repaintPresented(5);               // 6th drifted tick — escalate
    expect(poolOf(c).peek("c0")).toBeInstanceOf(NativeFrameSource);
    expect(c.decodePaths()["c0"]).toBe("native");
  });

  it("a healthy playing element inside the window never escalates",
    async () => {
    const ctx = recCtx();
    const c = new PreviewCoordinator();
    await c.attach(ctx, DETAIL(), "p");
    c.setNativeMode("assist");
    expect(await c.requestFrame(5)).toBe(5);
    const src = poolOf(c).peek("c0") as {
      el: { currentTime: number } | null };
    src.el = { currentTime: 5.5 / 24 };   // exactly on seekS
    for (let i = 0; i < 8; i++) c.repaintPresented(5);
    expect(poolOf(c).peek("c0"))
      .not.toBeInstanceOf(NativeFrameSource);
    expect(c.decodePaths()["c0"]).toBe("element");
  });
});
