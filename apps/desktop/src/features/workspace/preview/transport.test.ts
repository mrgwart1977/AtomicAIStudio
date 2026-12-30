// AVEP-P1-I12 — transport: play/pause/stop, seek/step, audio-clock
// authority + monotonic fallback, end-of-timeline, drift correction,
// disposal. Deterministic: injected raf + clock.
import { describe, expect, it, vi } from "vitest";
import type { TimelineClip, TimelineDetail, TimelineTrack } from "../../../api/types";
import { DRIFT_DEADBAND_FRAMES, PRESENT_LEAD_FRAMES, PreviewTransport } from "./transport";
import type { PreviewCoordinator } from "./coordinator";
import type { AudioPreviewEngine } from "../audioPreview";
import type { DrawOp } from "./compositor";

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

/* ── fake audio engine ──────────────────────────────────────────── */
class FakeEngine {
  state = "idle";
  tlS = 0;
  calls: string[] = [];
  positionS() { return this.tlS; }
  async load() { this.calls.push("load"); }
  async play(s: number) { this.calls.push(`play:${s}`); this.state = "playing"; this.tlS = s; }
  pause() { this.calls.push("pause"); this.state = "ready"; return this.tlS; }
  stop() { this.calls.push("stop"); this.state = "ready"; }
  async scrubTo(s: number) { this.calls.push(`scrub:${s}`); this.tlS = s; }
  async auditionOnce(s: number) { this.calls.push(`aud:${s}`); }
}

/* ── fake coordinator ───────────────────────────────────────────── */
class FakeCoord {
  programEndFrames = 72;
  currentOps: DrawOp[] = [];
  requested: number[] = [];
  repainted: number[] = [];
  video = new Map<string, {
    paused: boolean; seeking: boolean; currentTime: number;
    playbackRate: number; plays: number;
    play(): Promise<void>; pause(): void;
  }>();
  async requestFrame(n: number) { this.requested.push(n); return n; }
  repaintPresented(n: number) { this.repainted.push(n); return n; }
  prewarmed: [number, number][] = [];
  prewarmAhead(n: number, h: number) { this.prewarmed.push([n, h]); }
  hasDrawable(_id: string) { return false; }
  videoEl(id: string) { return this.video.get(id) ?? null; }
  /** P-4 — rendered-segment surfaces; the fake has no segments. */
  segmentRowFor(_n: number) { return null; }
  segmentEl(_n: number) { return null; }
  async dispose() {}
}

const vEl = () => ({
  paused: true, seeking: false, currentTime: 0,
  playbackRate: 1, plays: 0,
  play() { this.plays++; this.paused = false; return Promise.resolve(); },
  pause() { this.paused = true; },
});

/* ── injected raf + clock ───────────────────────────────────────── */
function rig(detail = DETAIL(), engine: FakeEngine | null = new FakeEngine()) {
  const coord = new FakeCoord();
  let t = 0;
  const rafQ: (() => void)[] = [];
  const seeks: number[] = [];
  const states: string[] = [];
  const tr = new PreviewTransport(
    coord as unknown as PreviewCoordinator, detail, "p",
    () => engine as unknown as AudioPreviewEngine,
    { onSeek: (f) => seeks.push(f), onState: (s) => states.push(s),
      raf: (cb) => { rafQ.push(cb); return rafQ.length; },
      caf: () => { rafQ.length = 0; },
      now: () => t });
  return { coord, engine, tr, rafQ, seeks, states,
    /** advance the injected clock by dt SECONDS. */
    advance: (dt: number) => { t += dt * 1000; } };
}

describe("PreviewTransport", () => {
  it("play anchors the monotonic clock and starts the tick loop", async () => {
    const { tr, coord, rafQ, states } = rig();
    await tr.play(10);
    expect(coord.requested).toEqual([10]);
    expect(states).toContain("playing");
    expect(rafQ.length).toBe(1);
    expect(tr.state).toBe("playing");
  });

  it("audio clock is authoritative when the engine is playing", async () => {
    const { tr, engine } = rig();
    await tr.play(0);
    engine!.tlS = 2.0;                    // audio says t=2s
    expect(tr.frame()).toBe(48);          // 2.0 × 24
    expect(tr.positionS()).toBe(2);
  });

  it("re-anchors after the audio await — a still-starting engine "
      + "leaves no wall-clock overshoot in the position or the seed",
    async () => {
    /* P6-R/R2 — eng.load's wall time must not leak into the
     * transport position: when the race resolves before the engine
     * is actually playing, positionS() would otherwise run
     * baseS + load-window ahead of the audio clock that lands
     * moments later, and elements seeded from it sit that far ahead
     * of every frame they should present (the run-16/23 presented-
     * lead signature). Re-anchoring after the await keeps the
     * monotonic fallback continuous with the audio start. */
    const eng = new FakeEngine();
    const r = rig(DETAIL(), eng);
    eng.load = async () => { r.advance(1.4); };
    eng.play = async (s: number) => {
      eng.calls.push(`play:${s}`); eng.state = "ready";
    };
    await r.tr.play(24);
    expect(r.tr.positionS()).toBeCloseTo(1.0, 9);
    /* when the engine flips to playing it starts near baseS — the
     * audio clock then continues the same position, no snap-back. */
    eng.tlS = 1.0; eng.state = "playing";
    expect(r.tr.positionS()).toBeCloseTo(1.0, 9);
  });

  it("falls back to the monotonic clock on silent timelines", async () => {
    const { tr, engine, advance } = rig(DETAIL(), new FakeEngine());
    engine!.state = "ready"; // engine exists but isn't playing
    await tr.play(0);
    engine!.state = "ready";
    advance(1.5);
    expect(tr.positionS()).toBeCloseTo(1.5, 9);
    expect(tr.frame()).toBe(36);
  });

  it("tick repaints when the frame index changes; seeks fire once", async () => {
    const { tr, coord, rafQ, seeks, advance } = rig(DETAIL(), null);
    await tr.play(0);
    advance(1 / 24 + 0.001);
    rafQ.pop()!();   // tick → frame 1
    expect(coord.repainted).toEqual([1]);
    expect(seeks).toEqual([1]);
    rafQ.pop()!();   // same frame — no repaint
    expect(coord.repainted).toEqual([1]);
  });

  it("end of timeline ends playback at the program end", async () => {
    const { tr, rafQ, seeks, states, advance } = rig(DETAIL(), null);
    await tr.play(70);
    advance(0.2);   // 74.8 > end 72
    rafQ.pop()!();
    expect(states.at(-1)).toBe("ended");
    expect(seeks.at(-1)).toBe(72);
    expect(tr.state).toBe("ended");
  });

  it("pause freezes position and stops the loop", async () => {
    const { tr, advance, rafQ } = rig(DETAIL(), null);
    await tr.play(0);
    advance(1.0);
    const f = tr.pause();
    expect(f).toBe(24);
    expect(tr.state).toBe("paused");
    expect(rafQ.length).toBe(0);
    advance(5);
    expect(tr.frame()).toBe(24);
  });

  it("stop rewinds to frame 0", async () => {
    const { tr, seeks, engine, coord } = rig();
    await tr.play(10);
    tr.stop();
    expect(engine!.calls).toContain("stop");
    expect(seeks.at(-1)).toBe(0);
    expect(coord.requested.at(-1)).toBe(0);
    expect(tr.state).toBe("idle");
    expect(tr.frame()).toBe(0);
    expect(tr.positionS()).toBe(0);
  });

  it("seek while playing restarts audio at the position (scrubTo)", async () => {
    const { tr, engine } = rig();
    await tr.play(0);
    engine!.state = "playing";
    await tr.seek(30);
    expect(engine!.calls).toContain(`scrub:${30 / 24}`);
  });

  it("seek while paused auditions the bounded window", async () => {
    const { tr, engine } = rig();
    await tr.seek(24);
    expect(engine!.calls).toContain("load");
    expect(engine!.calls).toContain(`aud:${1.0}`);
  });

  it("frame-step is silent (no audition) and pauses playback", async () => {
    const { tr, engine } = rig();
    await tr.play(0);
    await tr.step(1);
    expect(engine!.calls.filter((c) => c.startsWith("aud"))).toEqual([]);
    expect(tr.state).toBe("paused");
    const before = engine!.calls.length;
    await tr.step(-1);
    expect(engine!.calls.slice(before)
      .filter((c) => c.startsWith("aud"))).toEqual([]);
  });

  it("rapid seeks supersede — the last request is what lands", async () => {
    const { tr, coord, engine } = rig();
    await Promise.all([tr.seek(1), tr.seek(2), tr.seek(3)]);
    // Latest-wins coalescing: concurrent seeks collapse to ONE
    // engine audition + ONE frame request — never a decode storm.
    expect(tr.frame()).toBe(3);
    expect(coord.requested).toEqual([3]);
    expect(engine!.calls.filter((c) => c.startsWith("aud")))
      .toEqual([`aud:${3 / 24}`]);
  });

  it("a seek queued mid-flight still lands the newest position",
     async () => {
    const { tr, coord, engine } = rig();
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    // Hold the first seek inside its engine load; the second queues.
    const load0 = engine!.load.bind(engine);
    engine!.load = async () => { load0(); await gate; };
    const s1 = tr.seek(10);
    const s2 = tr.seek(20);
    release();
    await Promise.all([s1, s2]);
    // seek(10) bailed once superseded — no paint, no audition at 10.
    expect(tr.frame()).toBe(20);
    expect(coord.requested).toEqual([20]);
    expect(engine!.calls.filter((c) => c.startsWith("aud")))
      .toEqual([`aud:${20 / 24}`]);
  });

  it("a landed paused seek prewarms the bounded horizon", async () => {
    /* P6-R/R3 — once the frame is verified, the neighborhood warms
     * while the user inspects; a superseded seek warms nothing. */
    const { tr, coord } = rig(DETAIL(), null);
    await tr.seek(30);
    expect(coord.prewarmed).toEqual([[30, 288]]);
  });

  it("drift correction re-seeks an off-window video element", async () => {
    const { tr, coord, rafQ } = rig(DETAIL(), null);
    const el = vEl();
    coord.video.set("c0", el);
    coord.currentOps = [{
      clipId: "c0", kind: "clip", frameIdx: 0,
      winLo: 0, winHi: 1 / 24, seekS: 0.5 / 24,
      matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
      bx: 0, by: 0, opacity: 1,
    }];
    await tr.play(0);         // el.currentTime seeded to seekS+lead
    el.currentTime = 5.0;     // ~120 frames off — beyond the hard bound
    rafQ.pop()!();            // tick: same frame → drift check runs
    // Hard seek lands the biased target: frame start + present lead.
    expect(el.currentTime).toBeCloseTo(PRESENT_LEAD_FRAMES / 24, 9);
  });

  it("a video slightly ahead is rate-nudged down, not re-seeked", async () => {
    const { tr, coord, rafQ } = rig(DETAIL(), null);
    const el = vEl();
    coord.video.set("c0", el);
    coord.currentOps = [{
      clipId: "c0", kind: "clip", frameIdx: 0,
      winLo: 0, winHi: 1 / 24, seekS: 0.5 / 24,
      matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
      bx: 0, by: 0, opacity: 1,
    }];
    await tr.play(0);
    const mapped = PRESENT_LEAD_FRAMES / 24;  // biased target: frame start + lead
    // Ahead of the biased target by ~0.75 frames — inside the nudge
    // band: position untouched, playbackRate slows to reconverge.
    el.currentTime = mapped + PRESENT_LEAD_FRAMES / 24;
    rafQ.pop()!();
    expect(el.currentTime).not.toBeCloseTo(mapped - 1 / 24, 9);
    expect(el.playbackRate).toBeLessThan(1);
  });

  it("a video trailing past the deadband is rate-nudged up", async () => {
    const { tr, coord, rafQ } = rig(DETAIL(), null);
    const el = vEl();
    coord.video.set("c0", el);
    coord.currentOps = [{
      clipId: "c0", kind: "clip", frameIdx: 0,
      winLo: 0, winHi: 1 / 24, seekS: 0.5 / 24,
      matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
      bx: 0, by: 0, opacity: 1,
    }];
    await tr.play(0);
    // ~1 frame BEHIND the biased target — the P-6 systematic lag
    // signature: the scheduler speeds the element up, no seek stall.
    el.currentTime = PRESENT_LEAD_FRAMES / 24 - 1.0 / 24;
    rafQ.pop()!();
    expect(el.playbackRate).toBeGreaterThan(1);
  });

  it("a video stuck in 'seeking' still gets rate correction", async () => {
    /* P6-R/R2 — run-23: an element whose seeking flag never cleared
     * kept a ~8-frame lead all session long because the drift loop
     * skipped it entirely. Rate correction now still applies (only
     * the hard currentTime write stays gated on !seeking). */
    const { tr, coord, rafQ } = rig(DETAIL(), null);
    const el = vEl();
    coord.video.set("c0", el);
    coord.currentOps = [{
      clipId: "c0", kind: "clip", frameIdx: 0,
      winLo: 0, winHi: 1 / 24, seekS: 0.5 / 24,
      matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
      bx: 0, by: 0, opacity: 1,
    }];
    await tr.play(0);
    el.seeking = true;                      // flag stuck — never cleared
    el.currentTime = PRESENT_LEAD_FRAMES / 24 + 7.6 / 24;  // the observed ~8-frame lead
    const before = el.currentTime;
    rafQ.pop()!();
    expect(el.currentTime).toBe(before);    // no position write mid-seek
    expect(el.playbackRate).toBeLessThan(1); // but the nudge did land
  });

  it("a video inside the deadband restores rate 1.0", async () => {
    const { tr, coord, rafQ } = rig(DETAIL(), null);
    const el = vEl();
    coord.video.set("c0", el);
    coord.currentOps = [{
      clipId: "c0", kind: "clip", frameIdx: 0,
      winLo: 0, winHi: 1 / 24, seekS: 0.5 / 24,
      matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
      bx: 0, by: 0, opacity: 1,
    }];
    await tr.play(0);
    el.playbackRate = 1.3;   // a prior nudge must restore
    // inside the deadband: position within ±deadband of biased target
    el.currentTime = PRESENT_LEAD_FRAMES / 24 + DRIFT_DEADBAND_FRAMES * 0.5 / 24;
    rafQ.pop()!();
    expect(el.playbackRate).toBe(1);
  });

  it("steers the presented identity when rVFC mediaTime is fresh", async () => {
    /* R2 — runs 27-29: the canvas bitmap trails currentTime by a
     * variable pipeline depth, so a fresh rVFC mediaTime (the same
     * frame the canvas reads) outranks position. */
    const { tr, coord, rafQ } = rig(DETAIL(), null);
    const el = vEl() as ReturnType<typeof vEl> & {
      requestVideoFrameCallback:
        (cb: (n: number, m: { mediaTime: number }) => void) => number;
    };
    const cbs: ((n: number, m: { mediaTime: number }) => void)[] = [];
    el.requestVideoFrameCallback = (cb) => { cbs.push(cb); return cbs.length; };
    coord.video.set("c0", el);
    coord.currentOps = [{
      clipId: "c0", kind: "clip", frameIdx: 0,
      winLo: 0, winHi: 1 / 24, seekS: 0.5 / 24,
      matrix: [1, 0, 0, 1, 0, 0], fittedW: 0, fittedH: 0,
      bx: 0, by: 0, opacity: 1,
    }];
    await tr.play(10);
    rafQ.pop()!();            // first tick arms rVFC tracking
    const fire = (mediaTime: number) =>
      cbs.forEach((cb) => cb(0, { mediaTime }));
    // Position sits on the biased target but the presented bitmap
    // trails ~2 frames behind — position-mode would hold rate 1;
    // presented-mode must speed the element up.
    el.currentTime = 10 / 24 + PRESENT_LEAD_FRAMES / 24;
    fire(10 / 24 - 2 / 24);
    rafQ.pop()!();
    expect(el.playbackRate).toBeGreaterThan(1);
    // Presented lands inside the {f, f+1} window — rate restores even
    // though position now reads behind the biased target.
    el.currentTime = 10 / 24 + PRESENT_LEAD_FRAMES / 24 - 3 / 24;
    fire(10 / 24 + 0.6 / 24);
    rafQ.pop()!();
    expect(el.playbackRate).toBe(1);
  });

  it("dispose stops the loop; a stale tick does nothing", async () => {
    const { tr, coord, rafQ } = rig(DETAIL(), null);
    await tr.play(0);
    const staleTick = rafQ[0];
    tr.dispose();
    expect(rafQ.length).toBe(0);
    staleTick();   // guarded — no repaint, no reschedule
    expect(coord.repainted).toEqual([]);
    expect(rafQ.length).toBe(0);
  });
});
