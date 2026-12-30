/**
 * AVEP-P1-I12 — frame sources: bounded, revision-verified decoded
 * frames for the interactive composite.
 *
 * A video source is a muted <video> fed by an authenticated object URL
 * (`fetchAssetObjectUrl` — the token stays in the request header).
 * Frame identity is NEVER inferred from `seeked`/`currentTime` alone
 * (R01): when `requestVideoFrameCallback` is available the presented
 * frame's `mediaTime` is verified inside the expected presentation
 * window; otherwise the source is marked `verified=false` and the
 * coordinator surfaces the 'interactive (unverified mapping)' label.
 */
import {
  fetchAssetObjectUrl, fetchProxyObjectUrl, fetchSegmentObjectUrl,
} from "../../../api/client";

export interface Drawable {
  /** CanvasImageSource for ctx.drawImage — element or frame. */
  draw: CanvasImageSource | null;
  w: number;
  h: number;
}

export interface FrameResult {
  ok: boolean;
  /** Presented-frame verification status. */
  verified: boolean;
  reason?: string;
  drawable?: Drawable;
}

const SEEK_TIMEOUT_MS = 2000;
/** Presented-frame acceptance slack — mediaTime must land inside
 * [winLo, winHi) widened by half a frame to absorb clock jitter; the
 * window itself is frame-exact. */
const VERIFY_SLACK_FRAMES = 0.5;
/* P6-R — parked-element presentation pulse (see verifyPresentation):
 * `seeked` on a paused element does NOT guarantee the compositor
 * presents the new frame — run-24 showed rVFC pending ~30s until an
 * unrelated play, the canvas painting the stale parked frame all
 * along (cold-seek starvation 13-15s, boundary adoption gap). */
const PRESENT_HINT_MS = 350;
/* Bound the pulse's play time — a frame that never presents within
 * this window yields verified=false honestly instead of leaving the
 * element running (and drifting its decode position). */
const PULSE_CAP_MS = 800;
const REPARK_MS = 800;
/* After the pulse parks, the presented bitmap can take a beat to
 * reach the readable slot — probe briefly and repaint when it lands
 * (a drawImage-transparent draw stays black forever otherwise —
 * run-27: elements 'painted' at poll-end, canvas black all along). */
const SETTLE_PROBE_MS = 300, SETTLE_TRIES = 12;

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** After `seeked` lands, await the presentation verify; if nothing
 * presents within a bounded beat AND the element is parked (paused —
 * a playing element presents on its own), pulse play→pause so the
 * seeked frame really reaches the compositor. Run-25's rVFC trace
 * showed the pulse must outlast the presentation itself: a parked
 * element's first frame lands ~50-400ms after play(), and pausing
 * earlier cancels it — the pending rVFC then sits queued 30-50s
 * until the NEXT play. Run-27 showed the pause must land INSIDE the
 * first post-pulse presentation — parking in the rVFC freezes
 * currentTime at the presented frame's own timestamp, so decode
 * position and readable bitmap agree on the verified frame. A
 * post-hoc pause lets the element drift across the frame edge
 * (run-26's off-by-one); a re-seek back to the target invalidates
 * the just-presented readable slot — parked seeks never re-present,
 * so drawImage reads transparent and the canvas paints black
 * (run-27's 12-13s rows). onLate fires once the readable bitmap is
 * confirmed populated (or a late presentation lands). */
async function verifyPresentation(
  el: VFCVideo, verifyP: Promise<string | null>, targetS: number,
  onLate: () => void,
): Promise<string | null> {
  const first = await Promise.race([
    verifyP.then((v) => ({ done: true as const, v })),
    sleep(PRESENT_HINT_MS).then(() => ({ done: false as const })),
  ]);
  if (first.done) return first.v;
  if (!(el.paused && !el.ended)) return verifyP;

  /* One bounded play→park: a near-stopped rate wakes the
   * presentation pipeline while creeping slowly, and the pause
   * lands INSIDE the first presented frame — currentTime freezes at
   * the presented frame's own timestamp, so the readable bitmap and
   * the decode position agree on one frame. The rVFC handle is
   * always cancelled once the wait ends — a stale parked callback
   * would otherwise pause a later legitimate play. */
  const presentOnce = async (nearMediaTime?: number): Promise<void> => {
    if (!el.paused || el.ended) return;
    try {
      el.playbackRate = 0.0625;
      const pp = el.play();
      pp.catch(() => { /* play refused — element stays parked */ });
      let h: number | undefined;
      let done: (() => void) | null = null;
      const cap = setTimeout(() => done?.(), PULSE_CAP_MS);
      try {
        if (typeof el.requestVideoFrameCallback === "function") {
          await new Promise<void>((res) => {
            done = res;
            const park = () => {
              h = undefined;
              /* Pause INSIDE the presentation — position freezes at
               * the presented frame's own timestamp. */
              try { el.pause(); } catch { /* */ }
              try { el.playbackRate = 1; } catch { /* */ }
              res();
            };
            const onFrame = (_n: number, md: RVFCMeta) => {
              /* P6-R — a pulse after a seek can present the PRE-SEEK
               * frame first (the pipeline drains stale content before
               * the new position decodes): parking there freezes the
               * readable slot on the wrong frame while currentTime
               * lands at the target — the bound element then reads
               * 'painted' yet draws the stale bitmap (run-31's black
               * canvas with a painted, correctly-parked element).
               * The stale frame sits on EITHER side of the target
               * (forward seeks drain content below, backward seeks
               * drain content above) — keep pulsing until the pipeline
               * actually presents a frame NEAR the re-parked
               * position. */
              if (nearMediaTime != null && md.mediaTime != null
                  && Math.abs(md.mediaTime - nearMediaTime)
                    > 0.075) {
                h = el.requestVideoFrameCallback!(onFrame);
                return;
              }
              park();
            };
            h = el.requestVideoFrameCallback!(onFrame);
          });
        }
      } finally {
        clearTimeout(cap);
        if (h !== undefined) {
          try { el.cancelVideoFrameCallback?.(h); } catch { /* */ }
        }
        try { el.pause(); } catch { /* */ }
        try { el.playbackRate = 1; } catch { /* */ }
      }
    } catch { /* */ }
  };

  await presentOnce(targetS);
  const v = await verifyP;
  /* Re-land the exact parked position, then present THAT frame too:
   * drawImage reads the frame at currentTime on this stack — pulse
   * drift can leave the decode position past the frame edge
   * (run-26/28 lanes read +1) — while a bare re-seek leaves the
   * readable slot unpresented (run-27's black canvas). */
  try {
    el.currentTime = targetS;
    await Promise.race([
      new Promise<void>((r) =>
        el.addEventListener("seeked", () => r(), { once: true })),
      sleep(REPARK_MS)]);
  } catch { /* range ok */ }
  await presentOnce(targetS);
  /* The readable bitmap can populate a beat after the present —
   * probe-gate the repaint so the canvas re-draws when the frame
   * really lands; the armed rVFC covers a late presentation. */
  let tries = 0;
  const tick = () => {
    if (probeFramePaint(el) === "painted") { onLate(); return; }
    if (++tries < SETTLE_TRIES) setTimeout(tick, SETTLE_PROBE_MS);
  };
  setTimeout(tick, 150);
  if (typeof el.requestVideoFrameCallback === "function") {
    el.requestVideoFrameCallback(() => onLate());
  }
  return v;
}

type RVFCMeta = { mediaTime?: number; presentedFrames?: number };
type VFCVideo = HTMLVideoElement & {
  requestVideoFrameCallback?: (cb: (n: number, m: RVFCMeta) => void) => number;
  cancelVideoFrameCallback?: (h: number) => void;
};

export const rvfcSupported = (): boolean =>
  typeof HTMLVideoElement !== "undefined"
  && typeof (HTMLVideoElement.prototype as VFCVideo)
    .requestVideoFrameCallback === "function";

/* R2 — rVFC-presented media-time bookkeeping. The bitmap drawImage
 * reads trails currentTime by a VARIABLE pipeline depth (measured
 * ~0.2 frames on one element, ~1.9 on another across runs 27-29):
 * steering position alone leaves that depth as an uncorrected
 * identity error — a fixed lead cannot centre the accepted window
 * for both. The transport closes the loop on the presented mediaTime
 * itself (the same frame identity the canvas reads), falling back
 * to position+lead only until the first fresh sample exists. */
const presentedMap = new WeakMap<HTMLVideoElement,
  { t: number | null; at: number }>();

/** Arm a self-renewing rVFC chain on the element (idempotent). */
export function trackPresented(el: HTMLVideoElement): void {
  if (presentedMap.has(el)) return;
  const v = el as VFCVideo;
  if (typeof v.requestVideoFrameCallback !== "function") return;
  const s = { t: null as number | null, at: 0 };
  presentedMap.set(el, s);
  const arm = () => {
    v.requestVideoFrameCallback!((_n, md) => {
      s.t = md.mediaTime ?? null;
      s.at = performance.now();
      arm();
    });
  };
  arm();
}

/** Last presented mediaTime + wall-clock stamp, or null before the
 * first sample (a parked element's rVFC does not fire). */
export function presentedS(el: HTMLVideoElement)
    : { t: number; at: number } | null {
  const s = presentedMap.get(el);
  return s && s.t != null ? { t: s.t, at: s.at } : null;
}

/* R1-B — verified presentation probe. A synchronous drawImage into a
 * scratch canvas distinguishes "presenting to the compositor but the
 * readable frame never lands" (a fully TRANSPARENT draw — alpha 0)
 * from a genuinely black decoded frame (opaque alpha). Run 16 showed
 * a segment element RUNNING in-sync at readyState 4 whose drawImage
 * produced pure transparent-black — a compositor event alone is not
 * evidence the frame reaches the canvas bitmap. The draw itself is
 * also the cheapest decode nudge Chromium exposes: it requests the
 * element's current frame synchronously, so a post-seek probe helps
 * populate the readable-frame slot ahead of the real adoption. */
export type PaintProbe = "painted" | "blank" | "black" | "notready";

const PROBE_W = 8, PROBE_H = 4;
let probeCanvas: HTMLCanvasElement | null = null;

export function probeFramePaint(el: HTMLVideoElement | null): PaintProbe {
  let res: PaintProbe = "notready";
  if (!el || !el.isConnected || el.readyState < 2
      || el.videoWidth <= 0) {
    res = "notready";
  } else try {
    probeCanvas ??= document.createElement("canvas");
    probeCanvas.width = PROBE_W;
    probeCanvas.height = PROBE_H;
    const ctx = probeCanvas.getContext(
      "2d", { willReadFrequently: true });
    if (!ctx) return "notready";
    ctx.clearRect(0, 0, PROBE_W, PROBE_H);
    ctx.drawImage(el, 0, 0, el.videoWidth, el.videoHeight,
      0, 0, PROBE_W, PROBE_H);
    const d = ctx.getImageData(0, 0, PROBE_W, PROBE_H).data;
    /* 'blank' = fully transparent (no bitmap delivered); 'black' =
     * opaque but uniformly dark — a starved decoder presents black
     * frames with alpha=255, which an alpha-only read cannot separate
     * from real content (run-32: element playing on-position while
     * the canvas stayed black ~4s). A single lit probe pixel counts
     * as a painted frame — small marker content must not average
     * out to 'black'. */
    res = "blank";
    let opaque = 0, maxLum = 0;
    for (let i = 0; i < d.length; i += 4) {
      if (d[i + 3] === 0) continue;
      opaque++;
      const l = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
      if (l > maxLum) maxLum = l;
    }
    if (opaque > 0) res = maxLum > 12 ? "painted" : "black";
  } catch {
    res = "notready";
  }
  /* Probe history per testid — the harness reads window.__p6probe at
   * a failure row to learn WHEN each element's readable bitmap
   * actually populated (draw-time vs poll-end). */
  const id = el?.getAttribute?.("data-testid");
  if (id) {
    const w = window as unknown as
      { __p6probe?: Record<string, [number, string][]> };
    const m = (w.__p6probe ??= {});
    (m[id] ??= []).push([Math.round(performance.now()), res]);
    if (m[id]!.length > 24) m[id]!.shift();
  }
  return res;
}

/* R1-A — deterministic source lifecycle surface. Names follow the
 * architecture contract: a pooled source moves requested → preparing
 * → ready → active/retained → disposed (failed terminal). One pooled
 * identity = one owning source object; `owner` is a monotonic token
 * so stale asynchronous callbacks can be tied to the owning
 * generation rather than a bare element reference. */
export type SourceLifecycle =
  "requested" | "preparing" | "ready" | "active" | "retained"
  | "disposed" | "failed";

let sourceOwnerSeq = 0;

export class VideoFrameSource {
  private el: VFCVideo | null = null;
  private url: string | null = null;
  private readyP: Promise<void> | null = null;
  private lastSeek = 0;
  /** R1-A — monotonic ownership token: one pooled identity = one
   * owning source generation; stale callbacks key on the object,
   * never on a bare element. */
  readonly owner = ++sourceOwnerSeq;
  private settled: "ready" | "failed" | null = null;
  /** Did the last seek complete inside its verified window? */
  verified = false;
  /** Set by the owner: invoked when a seek that outlived the fast-
   * `seeked` bound finally lands while its request is still current —
   * the composite must repaint so the element's real presented frame
   * reaches the canvas rather than a frozen pre-seek draw. */
  latePresent: (() => void) | null = null;

  constructor(
    readonly projectId: string,
    readonly assetId: string,
    readonly fpsNum: number,
    readonly fpsDen: number,
    /** P-3 — when set, the element decodes this proxy row's blob
     * instead of the source asset. Frame identity is unchanged: the
     * proxy contract binds source frame N to proxy frame N (same
     * fps, PTS passthrough), so the same fpsNum/fpsDen and the same
     * presentation windows apply. */
    readonly proxyId: string | null = null,
  ) {}

  /** The decode tier this source binds — rep-flip retention keys on
   * it (a pooled element of the other tier stays warm but must never
   * present). */
  get rep(): "original" | "proxy" {
    return this.proxyId ? "proxy" : "original";
  }

  /** Set by dispose() — a prepare() still in flight must not finish
   * materializing an element nobody will ever dispose: the zombie
   * stays in the DOM decoding (same testid as the replacement), and
   * any drawable bound to it paints a frozen frame while the live
   * clone plays. */
  private dead = false;

  /** Load bytes + metadata once. */
  prepare(): Promise<void> {
    if (this.readyP) return this.readyP;
    if (this.dead) {
      return Promise.reject(new Error("source disposed"));
    }
    this.readyP = (async () => {
      const url = this.proxyId
        ? await fetchProxyObjectUrl(this.projectId, this.proxyId)
        : await fetchAssetObjectUrl(this.projectId, this.assetId);
      if (this.dead) {
        try { URL.revokeObjectURL(url); } catch { /* best effort */ }
        throw new Error("source disposed during prepare");
      }
      this.url = url;
      const el = document.createElement("video") as VFCVideo;
      el.muted = true;
      el.playsInline = true;
      el.preload = "auto";
      /* rVFC (and the presented frame drawImage reads) only update
       * for elements the compositor actually paints — an offscreen
       * or near-transparent element is skipped and drawImage keeps
       * returning the STALE last-presented frame (run-13/14: playing
       * elements at the correct currentTime still painted idx 0).
       * Keep the element painted but imperceptible: a single opaque
       * pixel in the viewport corner — the compositor cannot cull
       * what it must rasterize. */
      el.style.cssText = "position:fixed;left:0;top:0;"
        + "width:1px;height:1px;opacity:1;pointer-events:none";
      el.setAttribute("aria-hidden", "true");
      el.setAttribute("data-testid", this.proxyId
        ? `p1-px-${this.proxyId.slice(-6)}`
        : `p1-src-${this.assetId.slice(-6)}`);
      el.src = url;
      document.body.appendChild(el);
      this.el = el;
      trackPresented(el);
      await new Promise<void>((res, rej) => {
        const to = setTimeout(() => rej(new Error(
          "metadata load timed out")), SEEK_TIMEOUT_MS * 3);
        el.onloadedmetadata = () => { clearTimeout(to); res(); };
        el.onerror = () => {
          clearTimeout(to);
          rej(new Error(`media error ${el.error?.code ?? "?"}`));
        };
      });
      if (this.dead) {
        /* Dispose() ran while metadata was in flight — it already
         * detached the element; make the outcome honest. */
        this.el = null;
        throw new Error("source disposed during prepare");
      }
    })();
    this.readyP.then(
      () => { this.settled = "ready"; },
      () => { this.settled = "failed"; });
    return this.readyP;
  }

  /** R1-A — deterministic lifecycle surface (see SourceLifecycle). */
  get lifecycle(): SourceLifecycle {
    if (this.dead) return "disposed";
    if (this.settled === "failed") return "failed";
    if (this.settled !== "ready") {
      return this.readyP ? "preparing" : "requested";
    }
    const el = this.el;
    if (!el) return "requested";
    return el.paused ? "retained" : "active";
  }

  /** R1-B — does the element's presented frame reach a canvas bitmap?
   * 'blank' = presents to the compositor but drawImage reads fully
   * transparent — the F11 signature. */
  paintProbe(): PaintProbe { return probeFramePaint(this.el); }

  /** Seeks on this element serialize — concurrent callers supersede
   * each other at the gate but never interleave `currentTime` writes
   * and rVFC registrations (that storms the media pipeline). */
  private seekTail: Promise<unknown> = Promise.resolve();

  /** Decode frame `idx` (0-based source frame at fpsNum/fpsDen).
   * Seeks to mid-frame, awaits `seeked`, then — where rVFC exists —
   * verifies the NEXT presented frame's mediaTime inside [winLo,winHi).
   * Returns the drawable + verification status. */
  async frameAt(
    idx: number, winLo: number, winHi: number, gen: number,
    isCurrent: (g: number) => boolean,
  ): Promise<FrameResult> {
    await this.prepare();
    if (!isCurrent(gen)) return { ok: false, verified: false,
      reason: "superseded" };
    const el = this.el;
    if (!el || el.videoWidth <= 0) {
      return { ok: false, verified: false,
        reason: "video element has no decoded dimensions" };
    }
    const run = this.seekTail.then(
      () => this.seekAndVerify(el, idx, winLo, winHi, gen, isCurrent));
    this.seekTail = run.catch(() => { /* tail survives results */ });
    return run;
  }

  private async seekAndVerify(
    el: VFCVideo, idx: number, winLo: number, winHi: number,
    gen: number, isCurrent: (g: number) => boolean,
  ): Promise<FrameResult> {
    if (this.dead || this.el !== el || !isCurrent(gen)) {
      return { ok: false, verified: false, reason: "superseded" };
    }
    const target = (idx + 0.5) * this.fpsDen / this.fpsNum;
    this.lastSeek++;
    const seq = this.lastSeek;
    /* A seek that outlives the fast-path `seeked` bound still lands
     * later: keep one bounded late listener armed so the eventual
     * presentation reaches the canvas — otherwise the draw below
     * freezes the element's pre-seek frame forever. Superseded seeks
     * and stale generations guard out at fire time. */
    const late = () => {
      if (this.el !== el || !isCurrent(gen) || seq !== this.lastSeek) {
        return;
      }
      this.latePresent?.();
      if (typeof el.requestVideoFrameCallback === "function") {
        el.requestVideoFrameCallback(() => {
          if (this.el === el && isCurrent(gen)
            && seq === this.lastSeek) {
            this.latePresent?.();
          }
        });
      }
    };
    // Register rVFC BEFORE seeking — the callback must already be
    // pending when the post-seek frame presents; registering after
    // 'seeked' misses the only presentation a paused video makes.
    let verifyP: Promise<string | null> | null = null;
    if (typeof el.requestVideoFrameCallback === "function") {
      verifyP = new Promise<string | null>((res) => {
        const to = setTimeout(
          () => res("presented-frame callback never fired — "
            + "frame identity unverified"),
          SEEK_TIMEOUT_MS);
        el.requestVideoFrameCallback!((_n, meta) => {
          clearTimeout(to);
          const mt = meta?.mediaTime;
          const slack = VERIFY_SLACK_FRAMES * this.fpsDen / this.fpsNum;
          res(typeof mt === "number"
            && mt >= winLo - slack && mt < winHi + slack
            ? null : "presented frame outside the expected window");
        });
      });
    }
    el.currentTime = target;
    await new Promise<void>((res) => {
      const to = setTimeout(() => {
        el.removeEventListener("seeked", done);
        el.addEventListener("seeked", late, { once: true });
        setTimeout(() => el.removeEventListener("seeked", late),
          SEEK_TIMEOUT_MS * 6);
        res();
      }, SEEK_TIMEOUT_MS);
      const done = () => { clearTimeout(to); res(); };
      el.addEventListener("seeked", done, { once: true });
    });
    if (!isCurrent(gen) || seq !== this.lastSeek) {
      return { ok: false, verified: false, reason: "superseded" };
    }
    // Verification: the presented frame's mediaTime must sit inside
    // the expected window (widened by the declared slack).
    const verifyFail = verifyP
      ? await verifyPresentation(el, verifyP, target, late)
      : "requestVideoFrameCallback unavailable — frame identity unverified";
    const verified = verifyFail === null;
    if (!isCurrent(gen) || seq !== this.lastSeek) {
      return { ok: false, verified: false, reason: "superseded" };
    }
    this.verified = verified;
    /* P6-R — hand-back gate: the presented frame can take a beat to
     * reach the readable slot — returning the drawable while
     * drawImage still reads transparent guarantees the composite's
     * first draw paints black and only a lucky repaint fixes it
     * (run-27/28: elements 'painted' at poll-end, canvas black for
     * the whole deadline). Hold the return until a probe reads real
     * pixels — bounded, since a never-populating slot must not wedge
     * the seek tail; the armed late-present still repaints on a
     * late landing. */
    for (let i = 0; i < 16; i++) {
      /* Only a confirmed-EMPTY read justifies waiting — 'notready'
       * means the probe cannot judge (no canvas) and must not
       * stall the tail; 'black' is confirmed-empty (starved-decoder
       * output), never a reason to hand back early. */
      const p = probeFramePaint(el);
      if (p === "painted" || p === "notready") break;
      await sleep(150);
      if (this.dead || this.el !== el || !isCurrent(gen)
          || seq !== this.lastSeek) {
        return { ok: false, verified: false, reason: "superseded" };
      }
    }
    /* P6-R — slot watchdog: a starved element repopulates its
     * readable slot seconds after `seeked` returns (run-32 n=1000:
     * parked at the exact target, slot empty ~16s under media-pipeline
     * starvation, the armed rVFC queued with it — every draw painted
     * transparent past the poll deadline). The watchdog is the
     * rVFC-independent path: probe on a bounded interval, and when
     * the bitmap actually (re)populates, repaint through the armed
     * latePresent so the canvas recovers the moment the frame lands
     * — not when a callback happens to fire. */
    let prevEmpty = probeFramePaint(el) !== "painted";
    let ticks = 0;
    const wd = setInterval(() => {
      if (this.dead || this.el !== el || !isCurrent(gen)
          || seq !== this.lastSeek) {
        clearInterval(wd);
        return;
      }
      const empty = probeFramePaint(el) !== "painted";
      if (prevEmpty && !empty) {
        clearInterval(wd);
        this.latePresent?.();
        return;
      }
      prevEmpty = empty;
      /* ~16s window — one unconditional repaint covers a slot that
       * repopulated without a readable transition. */
      if (++ticks >= 54) {
        clearInterval(wd);
        this.latePresent?.();
      }
    }, 300);
    return {
      ok: true, verified,
      reason: verifyFail ?? undefined,
      drawable: { draw: el, w: el.videoWidth, h: el.videoHeight },
    };
  }

  /** Current presented frame without seeking (playback compositing). */
  current(): Drawable | null {
    const el = this.el;
    if (!el || el.videoWidth <= 0) return null;
    return { draw: el, w: el.videoWidth, h: el.videoHeight };
  }

  /** Bounded prewarm (E2-D): fetch + metadata + position near the
   * target WITHOUT verification — the boundary's real requestFrame
   * still verifies identity. The warm seek serializes behind any
   * queued verified work via seekTail; repeat transport ticks are
   * cheap (only a materially different target re-warms). */
  private warmedTo = Number.NaN;
  warm(targetS: number): void {
    if (this.dead) return;
    if (Number.isFinite(this.warmedTo)
        && Math.abs(this.warmedTo - targetS) < 0.5) return;
    this.warmedTo = targetS;
    const seq = this.lastSeek;
    void this.prepare().then(() => {
      const el = this.el;
      if (!el || this.dead) return;
      this.seekTail = this.seekTail.then(() => {
        /* Skip when a verified seek or a newer warm superseded this
         * queued position while prepare() was in flight — otherwise
         * a late-arriving warm could pull the element back to the
         * entry frame mid-playback. */
        if (this.dead || this.warmedTo !== targetS
            || this.lastSeek !== seq) return;
        try { el.currentTime = targetS; } catch { /* range ok */ }
        /* R1-B — after the warm seek lands, force one synchronous
         * draw so the element's readable-frame slot actually
         * populates: a parked element whose currentTime was set
         * lazily can otherwise still present a transparent bitmap
         * when the boundary adopts it. */
        el.addEventListener("seeked", () => {
          if (!this.dead) probeFramePaint(el);
        }, { once: true });
      });
    }).catch(() => { this.warmedTo = Number.NaN; });
  }

  /** Element access for transport (play/drift). */
  element(): VFCVideo | null { return this.el; }

  dispose(): void {
    this.dead = true;
    const el = this.el;
    this.el = null;
    this.readyP = null;
    this.latePresent = null;
    if (el) {
      el.onloadedmetadata = null; el.onerror = null;
      try { el.pause(); } catch { /* */ }
      el.remove();
      el.removeAttribute("src");
      try { el.load(); } catch { /* */ }
    }
    if (this.url) { URL.revokeObjectURL(this.url); this.url = null; }
  }
}

/** P-4 — a rendered preview segment as a frame source. The element
 * decodes one segment row's video-only blob. Frame identity is
 * EXACT and absolute-domain by contract: segment frame index j
 * presents global timeline frame `startFrame + j` (timestamp policy
 * 'tl-frame-indexed' — no clip-local re-anchoring, no fps
 * re-derivation). The same rVFC presented-frame verification applies
 * — the expected window is [j/fps, (j+1)/fps) at the segment's own
 * rate (the timeline timebase — the contract binds equal fps). */
export class SegmentFrameSource {
  private el: VFCVideo | null = null;
  private url: string | null = null;
  private readyP: Promise<void> | null = null;
  private lastSeek = 0;
  /** R1-A — monotonic ownership token (see VideoFrameSource). */
  readonly owner = ++sourceOwnerSeq;
  private settled: "ready" | "failed" | null = null;
  /** Same dispose-during-prepare guard as VideoFrameSource — a late
   * finish must not append a zombie element sharing the testid. */
  private dead = false;
  verified = false;
  /** Same late-landing repaint hook as `VideoFrameSource`. */
  latePresent: (() => void) | null = null;

  constructor(
    readonly projectId: string,
    readonly timelineId: string,
    readonly segmentId: string,
    /** Absolute tl frame this segment's index 0 presents. */
    readonly startFrame: number,
    readonly fpsNum: number,
    readonly fpsDen: number,
  ) {}

  prepare(): Promise<void> {
    if (this.readyP) return this.readyP;
    if (this.dead) {
      return Promise.reject(new Error("source disposed"));
    }
    this.readyP = (async () => {
      const url = await fetchSegmentObjectUrl(
        this.projectId, this.timelineId, this.segmentId);
      if (this.dead) {
        try { URL.revokeObjectURL(url); } catch { /* best effort */ }
        throw new Error("source disposed during prepare");
      }
      this.url = url;
      const el = document.createElement("video") as VFCVideo;
      el.muted = true;
      el.playsInline = true;
      el.preload = "auto";
      // Same compositor-visible parking as the clip source — an
      // unpainted element's presented frame never advances for
      // drawImage (see VideoFrameSource).
      el.style.cssText = "position:fixed;left:0;top:0;"
        + "width:1px;height:1px;opacity:1;pointer-events:none";
      el.setAttribute("aria-hidden", "true");
      el.setAttribute("data-testid",
        `p4-seg-${this.segmentId.slice(-6)}`);
      el.src = url;
      document.body.appendChild(el);
      this.el = el;
      trackPresented(el);
      await new Promise<void>((res, rej) => {
        const to = setTimeout(() => rej(new Error(
          "metadata load timed out")), SEEK_TIMEOUT_MS * 3);
        el.onloadedmetadata = () => { clearTimeout(to); res(); };
        el.onerror = () => {
          clearTimeout(to);
          rej(new Error(`media error ${el.error?.code ?? "?"}`));
        };
      });
      if (this.dead) {
        this.el = null;
        throw new Error("source disposed during prepare");
      }
    })();
    this.readyP.then(
      () => { this.settled = "ready"; },
      () => { this.settled = "failed"; });
    return this.readyP;
  }

  /** R1-A — deterministic lifecycle surface (see SourceLifecycle). */
  get lifecycle(): SourceLifecycle {
    if (this.dead) return "disposed";
    if (this.settled === "failed") return "failed";
    if (this.settled !== "ready") {
      return this.readyP ? "preparing" : "requested";
    }
    const el = this.el;
    if (!el) return "requested";
    return el.paused ? "retained" : "active";
  }

  /** R1-B — segment presentation probe (see VideoFrameSource). */
  paintProbe(): PaintProbe { return probeFramePaint(this.el); }

  private seekTail: Promise<unknown> = Promise.resolve();

  /** Decode the segment frame presenting absolute tl frame `n`. */
  async frameAt(
    n: number, gen: number,
    isCurrent: (g: number) => boolean,
  ): Promise<FrameResult> {
    await this.prepare();
    if (!isCurrent(gen)) {
      return { ok: false, verified: false, reason: "superseded" };
    }
    const el = this.el;
    if (!el || el.videoWidth <= 0) {
      return { ok: false, verified: false,
        reason: "segment element has no decoded dimensions" };
    }
    const run = this.seekTail.then(
      () => this.seekAndVerify(el, n, gen, isCurrent));
    this.seekTail = run.catch(() => { /* tail survives results */ });
    return run;
  }

  private async seekAndVerify(
    el: VFCVideo, n: number, gen: number,
    isCurrent: (g: number) => boolean,
  ): Promise<FrameResult> {
    if (this.dead || this.el !== el || !isCurrent(gen)) {
      return { ok: false, verified: false, reason: "superseded" };
    }
    // Segment-local index — global tl frame minus the segment origin.
    const j = n - this.startFrame;
    const target = (j + 0.5) * this.fpsDen / this.fpsNum;
    const winLo = j * this.fpsDen / this.fpsNum;
    const winHi = (j + 1) * this.fpsDen / this.fpsNum;
    this.lastSeek++;
    const seq = this.lastSeek;
    /* Same late-landing contract as the clip source: a slow `seeked`
     * must still repaint the canvas when it finally lands. */
    const late = () => {
      if (this.el !== el || !isCurrent(gen) || seq !== this.lastSeek) {
        return;
      }
      this.latePresent?.();
      if (typeof el.requestVideoFrameCallback === "function") {
        el.requestVideoFrameCallback(() => {
          if (this.el === el && isCurrent(gen)
            && seq === this.lastSeek) {
            this.latePresent?.();
          }
        });
      }
    };
    let verifyP: Promise<string | null> | null = null;
    if (typeof el.requestVideoFrameCallback === "function") {
      verifyP = new Promise<string | null>((res) => {
        const to = setTimeout(
          () => res("presented-frame callback never fired — "
            + "frame identity unverified"),
          SEEK_TIMEOUT_MS);
        el.requestVideoFrameCallback!((_n, meta) => {
          clearTimeout(to);
          const mt = meta?.mediaTime;
          const slack = VERIFY_SLACK_FRAMES * this.fpsDen / this.fpsNum;
          res(typeof mt === "number"
            && mt >= winLo - slack && mt < winHi + slack
            ? null : "presented frame outside the expected window");
        });
      });
    }
    el.currentTime = target;
    await new Promise<void>((res) => {
      const to = setTimeout(() => {
        el.removeEventListener("seeked", done);
        el.addEventListener("seeked", late, { once: true });
        setTimeout(() => el.removeEventListener("seeked", late),
          SEEK_TIMEOUT_MS * 6);
        res();
      }, SEEK_TIMEOUT_MS);
      const done = () => { clearTimeout(to); res(); };
      el.addEventListener("seeked", done, { once: true });
    });
    if (!isCurrent(gen) || seq !== this.lastSeek) {
      return { ok: false, verified: false, reason: "superseded" };
    }
    const verifyFail = verifyP
      ? await verifyPresentation(el, verifyP, target, late)
      : "requestVideoFrameCallback unavailable — frame identity unverified";
    const verified = verifyFail === null;
    if (!isCurrent(gen) || seq !== this.lastSeek) {
      return { ok: false, verified: false, reason: "superseded" };
    }
    this.verified = verified;
    /* P6-R — hand-back gate: the presented frame can take a beat to
     * reach the readable slot — returning the drawable while
     * drawImage still reads transparent guarantees the composite's
     * first draw paints black and only a lucky repaint fixes it
     * (run-27/28: elements 'painted' at poll-end, canvas black for
     * the whole deadline). Hold the return until a probe reads real
     * pixels — bounded, since a never-populating slot must not wedge
     * the seek tail; the armed late-present still repaints on a
     * late landing. */
    for (let i = 0; i < 16; i++) {
      /* Only a confirmed-EMPTY read justifies waiting — 'notready'
       * means the probe cannot judge (no canvas) and must not
       * stall the tail; 'black' is confirmed-empty (starved-decoder
       * output), never a reason to hand back early. */
      const p = probeFramePaint(el);
      if (p === "painted" || p === "notready") break;
      await sleep(150);
      if (this.dead || this.el !== el || !isCurrent(gen)
          || seq !== this.lastSeek) {
        return { ok: false, verified: false, reason: "superseded" };
      }
    }
    /* P6-R — slot watchdog: a starved element repopulates its
     * readable slot seconds after `seeked` returns (run-32 n=1000:
     * parked at the exact target, slot empty ~16s under media-pipeline
     * starvation, the armed rVFC queued with it — every draw painted
     * transparent past the poll deadline). The watchdog is the
     * rVFC-independent path: probe on a bounded interval, and when
     * the bitmap actually (re)populates, repaint through the armed
     * latePresent so the canvas recovers the moment the frame lands
     * — not when a callback happens to fire. */
    let prevEmpty = probeFramePaint(el) !== "painted";
    let ticks = 0;
    const wd = setInterval(() => {
      if (this.dead || this.el !== el || !isCurrent(gen)
          || seq !== this.lastSeek) {
        clearInterval(wd);
        return;
      }
      const empty = probeFramePaint(el) !== "painted";
      if (prevEmpty && !empty) {
        clearInterval(wd);
        this.latePresent?.();
        return;
      }
      prevEmpty = empty;
      /* ~16s window — one unconditional repaint covers a slot that
       * repopulated without a readable transition. */
      if (++ticks >= 54) {
        clearInterval(wd);
        this.latePresent?.();
      }
    }, 300);
    return {
      ok: true, verified,
      reason: verifyFail ?? undefined,
      drawable: { draw: el, w: el.videoWidth, h: el.videoHeight },
    };
  }

  current(): Drawable | null {
    const el = this.el;
    if (!el || el.videoWidth <= 0) return null;
    return { draw: el, w: el.videoWidth, h: el.videoHeight };
  }

  /** Bounded prewarm (E2-D) — position at the segment start so the
   * boundary's first verified frame isn't a cold decode. */
  private warmed = false;
  warm(): void {
    if (this.warmed || this.dead) return;
    this.warmed = true;
    const t = 0.5 * this.fpsDen / this.fpsNum;
    const seq = this.lastSeek;
    void this.prepare().then(() => {
      const el = this.el;
      if (!el || this.dead) return;
      this.seekTail = this.seekTail.then(() => {
        /* Skip if a verified seek superseded the warm while
         * prepare() was in flight — a late warm must not pull the
         * element back to the segment start mid-playback. */
        if (this.dead || this.lastSeek !== seq) return;
        try { el.currentTime = t; } catch { /* range ok */ }
        /* R1-B — force the readable frame to populate after the
         * warm seek lands (see VideoFrameSource.warm). */
        el.addEventListener("seeked", () => {
          if (!this.dead) probeFramePaint(el);
        }, { once: true });
      });
    }).catch(() => { this.warmed = false; });
  }

  element(): VFCVideo | null { return this.el; }

  dispose(): void {
    this.dead = true;
    const el = this.el;
    this.el = null;
    this.readyP = null;
    this.latePresent = null;
    if (el) {
      el.onloadedmetadata = null; el.onerror = null;
      try { el.pause(); } catch { /* */ }
      el.remove();
      el.removeAttribute("src");
      try { el.load(); } catch { /* */ }
    }
    if (this.url) { URL.revokeObjectURL(this.url); this.url = null; }
  }
}

export class ImageFrameSource {
  private img: HTMLImageElement | null = null;
  private url: string | null = null;
  private readyP: Promise<void> | null = null;
  /** R1-A — monotonic ownership token (see VideoFrameSource). */
  readonly owner = ++sourceOwnerSeq;
  private settled: "ready" | "failed" | null = null;
  /** Same dispose-during-prepare guard as the video sources. */
  private dead = false;
  /** Images never seek — declared so the pool's union type carries
   * the late-present contract uniformly; never invoked. */
  latePresent: (() => void) | null = null;

  constructor(
    readonly projectId: string, readonly assetId: string,
  ) {}

  prepare(): Promise<void> {
    if (this.readyP) return this.readyP;
    if (this.dead) {
      return Promise.reject(new Error("source disposed"));
    }
    this.readyP = (async () => {
      const url = await fetchAssetObjectUrl(this.projectId, this.assetId);
      if (this.dead) {
        try { URL.revokeObjectURL(url); } catch { /* best effort */ }
        throw new Error("source disposed during prepare");
      }
      this.url = url;
      const img = new Image();
      img.src = url;
      this.img = img;
      if (img.decode) await img.decode();
      else await new Promise<void>((res, rej) => {
        img.onload = () => res();
        img.onerror = () => rej(new Error("image decode failed"));
      });
      if (this.dead) {
        this.img = null;
        throw new Error("source disposed during prepare");
      }
    })();
    this.readyP.then(
      () => { this.settled = "ready"; },
      () => { this.settled = "failed"; });
    return this.readyP;
  }

  /** R1-A — deterministic lifecycle surface (see SourceLifecycle). */
  get lifecycle(): SourceLifecycle {
    if (this.dead) return "disposed";
    if (this.settled === "failed") return "failed";
    return this.settled === "ready" ? "ready"
      : this.readyP ? "preparing" : "requested";
  }

  async frameAt(
    _idx: number, _lo: number, _hi: number, gen: number,
    isCurrent: (g: number) => boolean,
  ): Promise<FrameResult> {
    await this.prepare();
    if (!isCurrent(gen)) return { ok: false, verified: false,
      reason: "superseded" };
    const img = this.img;
    if (!img || !img.complete || img.naturalWidth <= 0) {
      return { ok: false, verified: false,
        reason: "image has no decoded dimensions" };
    }
    return { ok: true, verified: true,
      drawable: { draw: img, w: img.naturalWidth,
        h: img.naturalHeight } };
  }

  /** Prewarm = the same bounded fetch+decode; images never seek. */
  warm(): void {
    if (this.dead) return;
    void this.prepare().catch(() => { /* retry later */ });
  }

  current(): Drawable | null {
    const img = this.img;
    if (!img || img.naturalWidth <= 0) return null;
    return { draw: img, w: img.naturalWidth, h: img.naturalHeight };
  }

  dispose(): void {
    this.dead = true;
    this.img = null; this.readyP = null;
    if (this.url) { URL.revokeObjectURL(this.url); this.url = null; }
  }
}

export type FrameSource = VideoFrameSource | ImageFrameSource
  | import("./nativeSource").NativeFrameSource;

/** Bounded LRU pool (Package H): at most `cap` live sources; evicting
 * the least-recently-used disposes element + object URL. Generic over
 * the source kind — clip sources and P-4 segment sources share the
 * mechanics but not the frameAt signature. */
export class SourcePool<T extends { dispose(): void } = FrameSource> {
  private sources = new Map<string, T>();
  private lru: string[] = [];

  constructor(readonly cap: number,
    private readonly make: (id: string) => T) {}

  get(clipId: string): T {
    let s = this.sources.get(clipId);
    if (!s) {
      s = this.make(clipId);
      this.sources.set(clipId, s);
    }
    this.lru = [clipId, ...this.lru.filter((k) => k !== clipId)];
    while (this.lru.length > this.cap) {
      const evict = this.lru.pop()!;
      this.sources.get(evict)?.dispose();
      this.sources.delete(evict);
    }
    return s;
  }

  /** Existing source without creating/touching LRU. */
  peek(clipId: string): T | undefined {
    return this.sources.get(clipId);
  }

  /** Insert an externally built source (bounded prewarm — the
   * factory only knows the CURRENT decode tier; a look-ahead source
   * for the next tier is built by the caller). Same cap eviction.
   * Ownership transfers on the call: an un-stored source is disposed
   * here — an orphan's prepare() would otherwise leave a live
   * element parked in the DOM forever. */
  put(clipId: string, s: T): void {
    if (this.sources.has(clipId)) { s.dispose(); return; }
    this.sources.set(clipId, s);
    this.lru = [clipId, ...this.lru.filter((k) => k !== clipId)];
    while (this.lru.length > this.cap) {
      const evict = this.lru.pop()!;
      this.sources.get(evict)?.dispose();
      this.sources.delete(evict);
    }
  }

  /** Iterate live sources (bounded pause sweep on a decode-tier
   * flip — no removal). */
  forEach(fn: (s: T) => void): void {
    for (const s of this.sources.values()) fn(s);
  }

  /** Drop one source (dispose + remove) — rep-mismatch eviction. */
  remove(clipId: string): void {
    const s = this.sources.get(clipId);
    if (!s) return;
    s.dispose();
    this.sources.delete(clipId);
    this.lru = this.lru.filter((k) => k !== clipId);
  }

  disposeAll(): void {
    for (const s of this.sources.values()) s.dispose();
    this.sources.clear(); this.lru = [];
  }

  get size(): number { return this.sources.size; }
}
