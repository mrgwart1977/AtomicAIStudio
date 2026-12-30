/**
 * AVEP-P1-I12 — playback transport (Package D/E).
 *
 * Clock authority: the existing audio preview engine when its plan has
 * audible clips (the qualified audio transport); otherwise a monotonic
 * wall clock anchored at play start. The playhead is always
 * floor(clock · fps) — audio never drops; video frames drop freely.
 *
 * During playback each active video element PLAYS at rate 1.0 (source
 * position advances src_fps/s = tl frame rate × source ratio — matched
 * by construction); drift is corrected by seeking when the presented
 * mediaTime leaves a ±DRIFT_FRAMES window. Rapid seeks supersede —
 * last request always wins (coordinator generation).
 */
import type { AudioPreviewEngine } from "../audioPreview";
import type { PreviewCoordinator } from "./coordinator";
import { VideoFrameSource, presentedS, trackPresented,
  probeFramePaint } from "./frameSource";
import { sourceMapping } from "./frameMap";
import type { TimelineDetail } from "../../../api/types";

export type TransportState =
  | "idle" | "playing" | "paused" | "buffering" | "ended";

/** Presentation scheduling vs the authoritative clock (E2-B): each
 * playing element is steered to sit PRESENT_LEAD_FRAMES timeline
 * frames AHEAD of the clock-mapped position — inside the accepted
 * {f, f+1} presented window — rather than trailing it. The element
 * genuinely decodes at that position; nothing about the reported
 * frame identity is shifted. The lead must sit above the measured pipeline depth: runs
 * 27/28 showed the media pipeline's presented-bitmap lag at
 * ~1.7-2 frames on this stack (elements parked at position
 * f+0.9 still read f-1 on the canvas), so presented =
 * floor(clock + lead - pipelineLag) centers the accepted
 * {f, f+1} window only when lead exceeds that lag. */
export const PRESENT_LEAD_FRAMES = 2.0;
/** |deviation| bounds in timeline frames: inside the deadband the
 * element restores rate 1.0; between deadband and HARD the element
 * rate-nudges toward the target (smooth catch-up, no seek stall);
 * beyond HARD the position is genuinely wrong (a region transition,
 * not drift) and a direct seek applies. */
export const DRIFT_DEADBAND_FRAMES = 0.2;
export const DRIFT_HARD_FRAMES = 8;
/** Bounded prewarm horizon (E2-D): sources covering this far ahead
 * of the playhead get materialized + positioned early so a region
 * boundary isn't a cold decode. ~12s at 24fps — run-12 showed the
 * fetch+metadata+first-frame pipeline costs ~4–9s under WebView2
 * software decode, so a 2s horizon still opened the boundary cold. */
export const PREWARM_HORIZON_FRAMES = 288;
/** Rate-nudge gain (per timeline frame of deviation) and bounds —
 * muted elements only; pitch is never affected. */
const DRIFT_RATE_GAIN = 0.15;
const RATE_MIN = 0.8, RATE_MAX = 1.3;
/* Starved-output recovery (P6-R/F11): a hidden playing element can
 * track the clock perfectly while presenting opaque-black output —
 * position steering cannot recover it. Consecutive 'black' probes
 * past BLACK_TICKS trigger a bounded pause+play nudge (breaks the
 * stall cycle without discarding queued decode — a currentTime
 * re-write under starvation resets the pipeline and prolongs the
 * blackout, run-33). Transient black during a fresh seek resolves
 * well inside the tick window. */
const BLACK_TICKS = 45;       // ~750ms at rAF cadence
const BLACK_NUDGE_S = 4.0;

export interface TransportHooks {
  onSeek?: (frame: number) => void;
  onState?: (s: TransportState) => void;
  /** rAF substitute for tests. */
  raf?: (cb: () => void) => number;
  caf?: (id: number) => void;
  now?: () => number;
}

export class PreviewTransport {
  private _state: TransportState = "idle";
  private rafId: number | null = null;
  private anchorS = 0;          // wall-clock anchor (silent fallback)
  private baseS = 0;            // timeline position at play start
  private playing: HTMLVideoElement[] = [];
  /** P-4 — the rendered segment element playing the composite, when
   * the playhead sits inside a served interval. */
  private playingSeg: HTMLVideoElement | null = null;
  private playingSegId: string | null = null;
  private segReqPending = false;
  private lastFrame = -1;
  private disposed = false;

  constructor(
    private coord: PreviewCoordinator,
    private detail: TimelineDetail,
    private projectId: string,
    /** Resolves the CURRENT engine each call — the owning surface may
     * dispose and lazily rebuild it across revisions. */
    private getEngine: () => AudioPreviewEngine | null,
    private hooks: TransportHooks = {},
  ) {}

  get state(): TransportState { return this._state; }
  private now(): number { return (this.hooks.now?.() ?? performance.now()) / 1000; }
  private raf(cb: () => void) {
    return (this.hooks.raf ?? ((f) => requestAnimationFrame(f)))(cb);
  }
  private caf(id: number) {
    (this.hooks.caf ?? ((i) => cancelAnimationFrame(i)))(id);
  }
  private setState(s: TransportState) {
    if (this._state === s) return;
    this._state = s; this.hooks.onState?.(s);
  }

  private fps(): number {
    return this.detail.fps_num / this.detail.fps_den;
  }
  private end(): number { return this.coord.programEndFrames; }
  /** Media-seconds of present lead (PRESENT_LEAD_FRAMES in timeline
   * frames) — positions are media times, so the lead converts through
   * the timeline rate directly. */
  private leadS(): number {
    return PRESENT_LEAD_FRAMES / this.fps();
  }

  private live = false; // position advances only while playing

  /** Timeline seconds of the transport position. Audio engine is the
   * authority when it is actually playing; else the monotonic anchor —
   * frozen at baseS when the transport isn't running. */
  positionS(): number {
    const eng = this.getEngine();
    if (eng && eng.state === "playing") return eng.positionS();
    if (!this.live) return this.baseS;
    return this.baseS + (this.now() - this.anchorS);
  }

  frame(): number {
    return Math.floor(this.positionS() * this.fps());
  }

  /** Seed authority: the frame an element should start FROM. While
   * the audio engine is still starting, positionS() runs on the
   * wall-clock anchor and advances past the media's real start —
   * seeding from frame() plants elements load-duration AHEAD, and
   * when the engine lands the clock snaps back but the seeded media
   * position does not (runs 24/28/29/30: ~30-frame presented leads
   * at startup). The seed reads the last ANCHORED position instead —
   * a late-landing engine leaves the element trailing by that gap,
   * which the presented loop converges upward within a beat. */
  private seedFrame(): number {
    const eng = this.getEngine();
    const s = eng && eng.state === "playing"
      ? eng.positionS() : this.baseS;
    return Math.floor(s * this.fps());
  }

  private tick = () => {
    if (this.disposed) return;
    const end = this.end();
    let f = Math.floor(this.positionS() * this.fps());
    if (f >= end) {
      this.pauseInternal();
      void this.coord.requestFrame(end);
      this.setState("ended");
      this.hooks.onSeek?.(end);
      return;
    }
    if (f !== this.lastFrame) {
      this.lastFrame = f;
      this.coord.repaintPresented(f);
      this.hooks.onSeek?.(f);
      this.syncSegmentPlayback(f);
      this.coord.prewarmAhead(f, PREWARM_HORIZON_FRAMES);
    }
    this.correctDrift();
    this.rafId = this.raf(this.tick);
  };

  /** P-4 — keep the covering segment element playing, and ONLY it:
   * a rendered segment is the whole composite — per-clip videos must
   * not also play beneath it (that would double-decode). A boundary
   * crossing swaps elements; an uncovered span pauses the segment and
   * lets the interactive sources run. */
  private syncSegmentPlayback(n: number): void {
    const row = this.coord.segmentRowFor(n);
    const el = row ? this.coord.segmentEl(n) : null;
    /* A covering segment row whose element was never decoded —
     * segSources only materialise through requestFrame, which nothing
     * calls during pure playback. Request once, then re-sync: the
     * covering element is the composite — clips must not run beneath. */
    if (row && !el) {
      if (!this.segReqPending) {
        this.segReqPending = true;
        void this.coord.requestFrame(n)
          .catch(() => { /* retried next tick */ })
          .then(() => {
            this.segReqPending = false;
            if (this._state === "playing")
              this.syncSegmentPlayback(this.frame());
          });
      }
      return;
    }
    if (el && row && this.playingSeg !== el) {
      this.stopClipVideos();
      const pos = (n - row.start_frame) * row.fps_den / row.fps_num
        + this.leadS();
      try { el.currentTime = pos; } catch { /* out-of-range ok */ }
      el.playbackRate = 1.0;
      el.play().catch(() => { /* keep-warm failed — frames still draw */ });
      this.playingSeg = el;
      this.playingSegId = row.id;
      return;
    }
    if (!el) {
      if (this.playingSeg) {
        try { this.playingSeg.pause(); } catch { /* */ }
        this.playingSeg = null;
        this.playingSegId = null;
      }
      // Uncovered region — clip videos resume under the playhead.
      this.startClipVideos(n);
    }
  }

  private stopClipVideos(): void {
    for (const v of this.playing) { try { v.pause(); } catch { /* */ } }
    this.playing = [];
  }

  /** Start the interactive sources presenting at frame n (uncovered
   * playback). Mirrors play()'s per-clip loop. The guard is on the
   * CURRENT op set, not on `playing.length` — stale entries (disposed
   * pool elements, paused elements whose play() was rejected) must not
   * suppress the requestFrame that decodes a fresh region's ops. */
  private startClipVideos(n: number): void {
    // Drop pool-disposed handles (el.remove() → isConnected false).
    this.playing = this.playing.filter((v) => v.isConnected);
    const clipOps = this.coord.currentOps.filter(
      (o) => o.kind === "clip");
    const allLive = clipOps.length > 0 && clipOps.every((o) => {
      const s = this.coord.source(o.clipId);
      if (s instanceof VideoFrameSource) {
        const el = s.element();
        return !!el && !el.paused && this.playing.includes(el);
      }
      /* Static sources need no playing element — the cached
       * drawable paints them. */
      return this.coord.hasDrawable(o.clipId);
    });
    if (allLive) return; // every covering element already running
    void this.coord.requestFrame(n).then(() => {
      if (this._state !== "playing") return;
      /* The decode resolved some time after the request — seed at the
       * LIVE clock + present lead, not the stale request frame. */
      const nNow = this.seedFrame(), lead = this.leadS();
      for (const op of this.coord.currentOps) {
        if (op.kind !== "clip") continue;
        const el = this.coord.videoEl(op.clipId);
        /* P6-R/R2 — the skip is on TRANSPORT-OWNED playing state, not
         * el.paused: an element mid-pulse inside requestFrame reads
         * paused=false yet is not adopted — park() then freezes it at
         * the pulse position and it loops unseeded forever (run-28/29
         * parked-at-future-frame signature). A paused-but-tracked
         * element also re-seeds: park-after-adopt must not strand it. */
        if (!el) continue;
        if (!el.paused && this.playing.includes(el)) continue;
        const clip = this.detail.clips.find((c) => c.id === op.clipId);
        const map = clip ? sourceMapping(clip, this.detail, nNow) : null;
        el.currentTime = (map
          ? map.srcPos.num / map.srcPos.den
            * clip!.src_fps_den / clip!.src_fps_num
          : op.seekS) + lead;
        el.playbackRate = 1.0;
        el.play().then(() => {
          if (!this.playing.includes(el)) this.playing.push(el);
        }).catch(() => { /* decode keep-warm failed */ });
      }
    });
  }

  /** Presentation scheduling (E2-B): steer one element toward the
   * clock-mapped position plus the present lead. Inside the deadband
   * the rate restores; between deadband and hard the element
   * rate-nudges (smooth catch-up — no seek stall, honest recovery
   * from decode starvation); beyond hard the position is genuinely
   * wrong (transition) and a direct seek lands the biased target. */
  private schedule(el: HTMLVideoElement, targetS: number,
                   measS = el.currentTime,
                   deadbandF = DRIFT_DEADBAND_FRAMES,
                   writeS = targetS): void {
    const devF = (measS - targetS) * this.fps();
    if (Math.abs(devF) > DRIFT_HARD_FRAMES) {
      /* P6-R/R2 — never write currentTime mid-seek (a second write
       * queues another seek and storms the pipeline), but a stuck
       * seeking element must not run at rate 1 while far off-target
       * either: nudge by sign so the deviation cannot keep growing
       * until the pending seek lands and the flag clears. */
      if (!el.seeking) {
        try { el.currentTime = writeS; } catch { /* range ok */ }
        el.playbackRate = 1.0;
      } else {
        el.playbackRate = devF > 0 ? RATE_MIN : RATE_MAX;
      }
    } else if (devF < -deadbandF) {
      el.playbackRate =
        1 + Math.min(-devF * DRIFT_RATE_GAIN, RATE_MAX - 1);
    } else if (devF > deadbandF) {
      el.playbackRate =
        1 - Math.min(devF * DRIFT_RATE_GAIN, 1 - RATE_MIN);
    } else if (el.playbackRate !== 1.0) {
      el.playbackRate = 1.0;
    }
  }

  /** Starved-output recovery: sustained 'black' probes while playing
   * (run-32: element tracking the clock at 8.12→12.55s while the
   * canvas read all-dark ~4s — decode/GPU starvation presents opaque
   * black, invisible to position steering). pause+play restarts the
   * presentation cycle while keeping buffered work; a currentTime
   * re-write was tried first and measurably prolonged the blackout
   * (run-33: each re-seek reset the starved pipeline — 5.4s black vs
   * ~1.1s unassisted). Bounded by tick count + cooldown so the
   * nudge's own transient black cannot storm. */
  private blackRun = new WeakMap<HTMLVideoElement,
    { n: number; last: number }>();
  private recoverBlack(el: HTMLVideoElement): void {
    const st = this.blackRun.get(el) ?? { n: 0, last: 0 };
    st.n = probeFramePaint(el) === "black" ? st.n + 1 : 0;
    const now = this.now();
    if (st.n >= BLACK_TICKS && !el.seeking
        && now - st.last > BLACK_NUDGE_S) {
      try {
        el.pause();
        void el.play().catch(() => { /* keep-warm failed */ });
      } catch { /* detached mid-nudge */ }
      st.last = now; st.n = 0;
    }
    this.blackRun.set(el, st);
  }

  /** Drift correction: each playing video's mediaTime is steered to
   * the clock-mapped position plus the present lead — bounded
   * rate-nudging for ordinary drift, a direct seek only beyond the
   * hard bound (a real position discontinuity, never routine lag). */
  private correctDrift(): void {
    const n = this.frame();
    const lead = this.leadS();
    // P-4 — segment playback: expected position is (n − origin)/fps.
    const segRow = this.coord.segmentRowFor(n);
    if (this.playingSeg && segRow && this.playingSegId === segRow.id) {
      const el = this.playingSeg;
      if (!el.paused && !el.seeking) {
        const expect = (n - segRow.start_frame)
          * segRow.fps_den / segRow.fps_num;
        trackPresented(el);
        const pres = presentedS(el);
        if (pres && performance.now() - pres.at < 600) {
          this.schedule(el, expect + 0.5 / this.fps(), pres.t,
            0.5, expect + lead);
        } else {
          this.schedule(el, expect + lead);
        }
        this.recoverBlack(el);
      }
      return; // the segment IS the composite — nothing else to correct
    }
    for (const op of this.coord.currentOps) {
      if (op.kind !== "clip") continue;
      const el = this.coord.videoEl(op.clipId);
      /* P6-R/R2 — a seeking element still takes rate correction (the
       * hard-seek branch inside schedule() stays gated on !seeking);
       * skipping it entirely left a run-23 element free-running with
       * a permanently-stuck seeking flag + a ~8-frame lead. */
      if (!el || el.paused) continue;
      const clip = this.detail.clips.find((c) => c.id === op.clipId)!;
      const map = sourceMapping(clip, this.detail, n);
      if (!map) continue;
      const expect = map.srcPos.num / map.srcPos.den
        * clip.src_fps_den / clip.src_fps_num;
      /* R2 — steer the PRESENTED identity when a fresh rVFC sample
       * exists: the bitmap the canvas reads trails position by a
       * variable pipeline depth (~0.2-2f across runs), so position
       * steering leaves a systematic lead/lag. The presented target
       * is the window centre (f+0.5) with a half-window deadband;
       * the hard write still lands the position+lead convention. */
      trackPresented(el);
      const pres = presentedS(el);
      if (pres && performance.now() - pres.at < 600) {
        this.schedule(el, expect + 0.5 / this.fps(), pres.t,
          0.5, expect + lead);
      } else {
        this.schedule(el, expect + lead);
      }
      this.recoverBlack(el);
    }
  }

  /** Start playback from timeline frame f. */
  async play(f: number): Promise<void> {
    const fps = this.fps();
    const end = this.end();
    if (f >= end) f = 0;
    // Static composite at the start frame first — the picture lands
    // before audio/video motion. The playback hint also opens the
    // native decode session here — its spawn overlaps the awaited
    // seed decode + engine warmup, so the first clocked tick streams
    // a session read instead of paying a cold spawn after the clock
    // is already running (the startup-transient signature).
    await this.coord.requestFrame(f, true);
    if (this.disposed) return;
    this.baseS = f / fps;
    this.anchorS = this.now();
    this.live = true;
    this.lastFrame = f;
    // Audio engine authority when it can play — load() is keyed, so a
    // repeat play re-decodes nothing. play() is bounded: a pending
    // AudioContext resume must not wedge the transport — the monotonic
    // clock carries the playhead until audio lands.
    const eng = this.getEngine();
    if (eng) {
      try {
        await eng.load(this.detail, this.projectId);
        await Promise.race([eng.play(this.baseS),
          new Promise<void>((r) => setTimeout(r, 4000))]);
      } catch { /* audio-less ok — monotonic clock is the fallback */ }
    }
    /* P6-R/R2 — re-anchor to the settled clock. During eng.load the
     * anchor's wall clock ran ahead of the audio start; when audio
     * lands, positionS() flips to eng.positionS() and snaps BACK by
     * the load window — elements seeded from the pre-snap wall clock
     * then sit load-duration ahead of the real clock (the run-16/23
     * presented-lead signature). Re-anchoring here keeps the
     * monotonic fallback continuous with the audio position (or the
     * frozen base when audio never started), so the seed below maps
     * the same position the clock will actually present. */
    this.baseS = eng && eng.state === "playing"
      ? eng.positionS() : this.baseS;
    this.anchorS = this.now();
    // Videos under the playhead begin playing from their mapped
    // point — or the covering segment plays the whole composite.
    // play() is keep-warm, never awaited: a pending media promise
    // (e.g. WebView2 deferring until canplay) must not block the
    // transport — the repaint loop draws frames either way.
    /* Seed positions from the LIVE clock + present lead — audio has
     * already advanced past f by the async setup, so seeding at the
     * request frame would start every element trailing it. */
    const n0 = this.seedFrame();
    const lead = this.leadS();
    const segRow = this.coord.segmentRowFor(n0);
    if (segRow) {
      const el = this.coord.segmentEl(n0);
      if (el) {
        el.currentTime = (n0 - segRow.start_frame)
          * segRow.fps_den / segRow.fps_num + lead;
        el.playbackRate = 1.0;
        el.play().catch(() => { /* keep-warm failed — frames still draw */ });
        this.playingSeg = el;
        this.playingSegId = segRow.id;
      }
    } else {
      for (const op of this.coord.currentOps) {
        if (op.kind !== "clip") continue;
        const el = this.coord.videoEl(op.clipId);
        if (!el) continue;
        const clip = this.detail.clips.find((c) => c.id === op.clipId);
        const map = clip ? sourceMapping(clip, this.detail, n0) : null;
        el.currentTime = (map
          ? map.srcPos.num / map.srcPos.den
            * clip!.src_fps_den / clip!.src_fps_num
          : op.seekS) + lead;
        el.playbackRate = 1.0;
        el.play().catch(() => { /* decode keep-warm failed — frames still draw */ });
        this.playing.push(el);
      }
    }
    this.setState("playing");
    this.rafId = this.raf(this.tick);
  }

  private pauseInternal(): number {
    this.stopClipVideos();
    if (this.playingSeg) {
      try { this.playingSeg.pause(); } catch { /* */ }
      this.playingSeg = null;
      this.playingSegId = null;
    }
    const pos = this.positionS();
    this.live = false;
    const eng = this.getEngine();
    if (eng?.state === "playing") {
      const p = eng.pause();
      this.baseS = p; this.anchorS = this.now();
      return p;
    }
    this.baseS = pos; this.anchorS = this.now();
    return pos;
  }

  pause(): number {
    if (this._state !== "playing") return this.frame();
    if (this.rafId !== null) { this.caf(this.rafId); this.rafId = null; }
    const pos = this.pauseInternal();
    this.setState("paused");
    return Math.floor(pos * this.fps());
  }

  stop(): void {
    if (this.rafId !== null) { this.caf(this.rafId); this.rafId = null; }
    this.pauseInternal();
    this.getEngine()?.stop();
    this.lastFrame = 0;
    this.baseS = 0; this.anchorS = this.now();
    this.setState("idle");
    this.hooks.onSeek?.(0);
    void this.coord.requestFrame(0);
  }

  /* Seeks serialize: a request arriving while one runs replaces the
   * pending one (latest wins) — engine loads, auditions and element
   * seeks never race each other, which would storm the media
   * pipeline. The playhead itself updates synchronously below. */
  private pendingSeek: { frame: number; audition: boolean } | null = null;
  private seekRunner: Promise<void> | null = null;

  /** Seek — verified frame decode (P-1 path). `audition` plays the
   * established bounded audio window; frame-steps pass false so
   * stepping stays silent. */
  async seek(frame: number, audition = true): Promise<void> {
    const f = Math.max(0, Math.min(frame, this.end()));
    this.lastFrame = f;
    this.baseS = f / this.fps(); this.anchorS = this.now();
    this.pendingSeek = this.pendingSeek
      ? { frame: f, audition: this.pendingSeek.audition || audition }
      : { frame: f, audition };
    if (this.seekRunner) { await this.seekRunner; return; }
    this.seekRunner = this.drainSeeks();
    await this.seekRunner;
  }

  private async drainSeeks(): Promise<void> {
    try {
      while (this.pendingSeek && !this.disposed) {
        const req = this.pendingSeek;
        this.pendingSeek = null;
        await this.doSeek(req.frame, req.audition,
          () => this.pendingSeek !== null);
      }
    } finally {
      this.seekRunner = null;
    }
  }

  private async doSeek(f: number, audition: boolean,
                       superseded: () => boolean): Promise<void> {
    if (superseded()) return;
    const s = f / this.fps();
    const eng = this.getEngine();
    if (eng) {
      try {
        if (eng.state === "playing") {
          await eng.scrubTo(s);
        } else if (audition) {
          await eng.load(this.detail, this.projectId);
          if (!superseded()) await eng.auditionOnce(s);
        }
      } catch { /* */ }
    }
    if (superseded()) return;
    await this.coord.requestFrame(f);
    this.hooks.onSeek?.(f);
    /* P6-R/R3 — once the landed frame is verified, warm the bounded
     * horizon around it while the user inspects: the next seek or
     * the start of playback reuses a prepared source instead of a
     * cold metadata+seek chain. Caps stay the pool's — a full pool
     * simply skips. */
    if (this._state !== "playing" && !superseded()) {
      this.coord.prewarmAhead(f, PREWARM_HORIZON_FRAMES);
    }
  }

  /** Frame-step (paused semantics) — verified decoded frame, silent. */
  async step(delta: number): Promise<void> {
    if (this._state === "playing") this.pause();
    await this.seek(this.frame() + delta, false);
  }

  dispose(): void {
    this.disposed = true;
    if (this.rafId !== null) { this.caf(this.rafId); this.rafId = null; }
    for (const el of this.playing) { try { el.pause(); } catch { /* */ } }
    this.playing = [];
    if (this.playingSeg) {
      try { this.playingSeg.pause(); } catch { /* */ }
      this.playingSeg = null;
      this.playingSegId = null;
    }
  }
}
