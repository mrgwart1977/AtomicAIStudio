/**
 * P6-N — native-assisted verified frame delivery (frontend half).
 *
 * A NativeFrameSource decodes source frames through the backend's
 * supervised FFmpeg path (`native-frame/v1` contract) instead of an
 * HTML video element. Frame identity is NEVER inferred: the backend
 * echoes the decoded frame's own pts-derived source index in
 * X-NF-Source-Frame and the source refuses any mismatch — a delivered
 * drawable is always the verified requested frame (or an honest
 * failure). A delivered bitmap is always drawable content — the
 * element-path 'blank' (transparent-slot) state cannot occur; a
 * legitimately black decoded frame reports 'black' like any painted
 * surface, and luma alone never marks it invalid (P6-F15).
 *
 * Bounded: pending requests are serialized per source, superseded
 * requests cancel their decoder through the cancel identity, and the
 * bitmap cache is byte- and frame-capped with close() on eviction.
 */
import { getBackendInfo } from "../../../api/client";
import type { Drawable, FrameResult, PaintProbe } from "./frameSource";

export type NativeRep =
  | { kind: "original"; asset_id: string; sha256?: string }
  | { kind: "proxy"; proxy_id: string; sha256?: string }
  | { kind: "segment"; segment_id: string; sha256?: string };

export interface NativeFrameResponse {
  bitmap: ImageBitmap;
  /** Verified decoded source frame (backend-established identity). */
  sourceFrame: number;
  elapsedMs: number;
  sessionId?: string;
  skipped?: number;
}

async function rawFetch(path: string, body: unknown): Promise<Response> {
  const { baseUrl, token } = await getBackendInfo();
  return fetch(`${baseUrl}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Atomic-Token": token,
    },
    body: JSON.stringify(body),
  });
}

async function toResult(res: Response, want: number,
): Promise<NativeFrameResponse> {
  if (!res.ok) {
    const detail = await res.text().catch(() => res.statusText);
    throw new Error(`${res.status}: ${detail.slice(0, 240)}`);
  }
  document.title = "NF:parse";
  const got = Number(res.headers.get("X-NF-Source-Frame"));
  if (!Number.isFinite(got)) {
    throw new Error("native delivery carried no decoded-frame identity");
  }
  if (got !== want) {
    throw new Error(
      `decoded identity mismatch: requested ${want}, got ${got}`);
  }
  const w = Number(res.headers.get("X-NF-Width"));
  const h = Number(res.headers.get("X-NF-Height"));
  document.title = "NF:buf";
  const buf = await res.arrayBuffer();
  if (buf.byteLength !== w * h * 4) {
    throw new Error(
      `payload ${buf.byteLength}B != ${w}x${h}x4 — refusing`);
  }
  document.title = "NF:bmp";
  const bitmap = await createImageBitmap(
    new ImageData(new Uint8ClampedArray(buf), w, h));
  document.title = "NF:bmpdone";
  return {
    bitmap, sourceFrame: got,
    elapsedMs: Number(res.headers.get("X-NF-Elapsed-Ms") ?? 0),
    sessionId: res.headers.get("X-NF-Session") ?? undefined,
    skipped: Number(res.headers.get("X-NF-Skipped") ?? 0),
  };
}

/** One-shot verified frame request (N1-B/N1-C). */
export async function nativeFrame(
  projectId: string, req: {
    timeline_id: string;
    timeline_revision: number;
    representation: NativeRep;
    source_frame: number;
    global_frame?: number;
    fps_num: number;
    fps_den: number;
    width: number;
    height: number;
    request_gen: number;
    cancel_token?: string;
  }): Promise<NativeFrameResponse> {
  const res = await rawFetch(
    `/api/projects/${projectId}/native-frame`,
    { contract: "native-frame/v1", ...req });
  return toResult(res, req.source_frame);
}

/** Cancellation identity — superseded decodes terminate (N1-B/N2-A). */
export function nativeCancel(projectId: string, token: string): void {
  void rawFetch(`/api/projects/${projectId}/native-frame/cancel`,
    { cancel_token: token }).catch(() => { /* best effort */ });
}

/* ---- bounded persistent session client (N2/N3 path) ---- */

export async function nativeSessionOpen(
  projectId: string, req: {
    timeline_id: string;
    timeline_revision: number;
    representation: NativeRep;
    source_frame: number;
    fps_num: number;
    fps_den: number;
    width: number;
    height: number;
  }): Promise<{ sessionId: string }> {
  const res = await rawFetch(
    `/api/projects/${projectId}/native-sessions`,
    { contract: "native-frame/v1", ...req });
  if (!res.ok) {
    const detail = await res.text().catch(() => res.statusText);
    throw new Error(`${res.status}: ${detail.slice(0, 240)}`);
  }
  const j = await res.json();
  return { sessionId: j.session_id };
}

export async function nativeSessionFrame(
  projectId: string, sessionId: string, sourceFrame: number,
  timeoutS?: number, cancelToken?: string,
): Promise<NativeFrameResponse> {
  const res = await rawFetch(
    `/api/projects/${projectId}/native-sessions/${sessionId}/frame`,
    { source_frame: sourceFrame, timeout_s: timeoutS,
      cancel_token: cancelToken });
  return toResult(res, sourceFrame);
}

export function nativeSessionClose(projectId: string,
  sessionId: string): void {
  void getBackendInfo().then(({ baseUrl, token }) =>
    fetch(`${baseUrl}/api/projects/${projectId}/native-sessions/`
      + sessionId, { method: "DELETE",
        headers: { "X-Atomic-Token": token } })
  ).catch(() => { /* best effort */ });
}

/* ---- native frame source (FrameSource contract) ---- */

/** Bitmap LRU bounds — the element path's decoder cache has no such
 * contract; native delivery declares it mechanically (§10). */
const CACHE_MAX_FRAMES = 24;
const CACHE_MAX_BYTES = 48 * 1024 * 1024;

let nativeOwnerSeq = 0;
/** Harness/verification counters — read via window.__p6native. */
const stats = { requests: 0, delivered: 0, cancelled: 0,
  failed: 0, bytes: 0, decodeMs: 0, sessions: 0, heldTicks: 0,
  cacheFrames: 0, cacheBytes: 0 };
if (typeof window !== "undefined") {
  (window as unknown as { __p6native?: typeof stats }).__p6native = stats;
}
export const nativeStats = stats;

export class NativeFrameSource {
  readonly owner = ++nativeOwnerSeq;
  verified = true;
  latePresent: (() => void) | null = null;
  private dead = false;
  private last: Drawable | null = null;
  private seq = 0;
  private inFlight: string | null = null;
  private cache = new Map<number, ImageBitmap>();
  private cacheLru: number[] = [];
  private cacheBytes = 0;
  /* N2-C — bounded persistent decode session, promoted after two
   * sequential deliveries. Session reads are serialized through
   * sessChain so a superseded read still completes before the next —
   * the server's forward-only queue ordering is never raced. */
  private sessId: string | null = null;
  private sessChain: Promise<unknown> = Promise.resolve();
  private sessOpenP: Promise<void> | null = null;
  private seqStreak = 0;
  private lastDelivered = -1;

  constructor(
    readonly projectId: string,
    readonly rep: NativeRep,
    /** Canonical source dims — decode target = these, profile-capped. */
    readonly srcW: number,
    readonly srcH: number,
    readonly fpsNum: number,
    readonly fpsDen: number,
    readonly timelineId: string,
    readonly revision: number,
    /** Decode height bound (profile max_h). */
    readonly profileH: number = 1080,
  ) {}

  private dims(): { w: number; h: number } {
    const scale = Math.min(1, this.profileH / Math.max(1, this.srcH));
    return {
      w: Math.max(2, Math.round(this.srcW * scale) & ~1),
      h: Math.max(2, Math.round(this.srcH * scale) & ~1),
    };
  }

  get repKind(): string { return this.rep.kind; }

  /* A bitmap may still be referenced by an in-flight canvas raster
   * op — a synchronous close() on that bitmap can wedge the WV2
   * raster path (P6-N run: first eviction deadlocked the renderer at
   * exactly the 48MiB bound). Ownership still transfers — the close
   * is deferred one macrotask so pending raster work drains first. */
  private static deferClose(b: ImageBitmap): void {
    setTimeout(() => { try { b.close(); } catch { /* already gone */ } },
      50);
  }

  private cachePut(idx: number, bmp: ImageBitmap): void {
    const old = this.cache.get(idx);
    if (old) {
      NativeFrameSource.deferClose(old);
      const bytes = old.width * old.height * 4;
      this.cacheBytes -= bytes;
      stats.cacheBytes -= bytes; stats.cacheFrames--;
    }
    this.cache.set(idx, bmp);
    this.cacheBytes += bmp.width * bmp.height * 4;
    stats.cacheBytes += bmp.width * bmp.height * 4;
    stats.cacheFrames++;
    this.cacheLru = [idx, ...this.cacheLru.filter((k) => k !== idx)];
    while (this.cacheLru.length > CACHE_MAX_FRAMES
        || this.cacheBytes > CACHE_MAX_BYTES) {
      const k = this.cacheLru.pop()!;
      const b = this.cache.get(k);
      if (b) {
        NativeFrameSource.deferClose(b);
        const bytes = b.width * b.height * 4;
        this.cacheBytes -= bytes;
        stats.cacheBytes -= bytes; stats.cacheFrames--;
      }
      this.cache.delete(k);
    }
  }

  private cacheGet(idx: number): ImageBitmap | null {
    const b = this.cache.get(idx);
    if (!b) return null;
    this.cacheLru = [idx, ...this.cacheLru.filter((k) => k !== idx)];
    return b;
  }

  /** Clip-source frameAt (same shape as VideoFrameSource's).
   * `playback` marks a clock-driven request — the first successful
   * playback delivery promotes the session eagerly rather than
   * waiting for the forward streak (playback IS sequential). */
  async frameAt(
    idx: number, _winLo: number, _winHi: number, gen: number,
    isCurrent: (g: number) => boolean, globalFrame?: number,
    playback = false,
  ): Promise<FrameResult> {
    if (this.dead) {
      return { ok: false, verified: false, reason: "source disposed" };
    }
    const hit = this.cacheGet(idx);
    if (hit) {
      this.last = { draw: hit, w: hit.width, h: hit.height };
      return { ok: true, verified: true, drawable: this.last };
    }
    const seq = ++this.seq;
    const token = `nf${this.owner}-${seq}`;
    this.inFlight = token;
    stats.requests++;
    /* Playback promotion is eager: a clock-driven request is already
     * sequential intent — open the session in PARALLEL with this
     * one-shot so the next tick streams (~30ms) instead of paying
     * another ~270ms one-shot while the streak builds. */
    const opening = playback && !this.sessId && !this.sessOpenP
      && !this.dead;
    if (opening) this.sessOpenP = this.openSession(idx + 1);
    try {
      const res = await this.deliver(
        idx, gen, token, globalFrame, opening);
      if (this.dead || !isCurrent(gen) || seq !== this.seq) {
        NativeFrameSource.deferClose(res.bitmap);
        return { ok: false, verified: false, reason: "superseded" };
      }
      stats.delivered++;
      stats.bytes += res.bitmap.width * res.bitmap.height * 4;
      stats.decodeMs += res.elapsedMs;
      document.title = `NF${this.owner}:${idx}:put`;
      this.cachePut(idx, res.bitmap);
      this.last = { draw: res.bitmap, w: res.bitmap.width,
        h: res.bitmap.height };
      document.title = `NF${this.owner}:${idx}:ret`;
      /* N2-C/N3 promotion — consecutive FORWARD deliveries within a
       * small horizon mark a sequential pattern: playback ticks hold
       * while a one-shot decode is in flight (~6-7 frames), so
       * presented targets advance +1..+8 — still sequential. Once
       * promoted, ~30ms session reads collapse the gap back to +1.
       * Backward or distant reads reset it. */
      const fwd = idx - this.lastDelivered;
      this.seqStreak = fwd >= 1 && fwd <= 8 ? this.seqStreak + 1 : 0;
      this.lastDelivered = idx;
      if (this.seqStreak >= 2 && !this.sessId && !this.sessOpenP
          && !this.dead) {
        this.sessOpenP = this.openSession(idx + 1);
      }
      return { ok: true, verified: true, drawable: this.last };
    } catch (e) {
      stats.failed++;
      return { ok: false, verified: false,
        reason: (e as Error).message };
    } finally {
      if (this.inFlight === token) this.inFlight = null;
      else nativeCancel(this.projectId, token);
    }
  }

  /** Client-side delivery bound — the server's decode ceilings are
   * authoritative but a wedged connection must still resolve as an
   * honest failure, never a stalled request (N2-A). */
  private static READ_BOUND_MS = 30000;

  private static bounded<T>(p: Promise<T>, ms: number,
      what: string): Promise<T> {
    return Promise.race([p, new Promise<never>((_r, j) =>
      setTimeout(() => j(new Error(`${what} exceeded ${ms}ms`)),
        ms))]);
  }

  /** N2 — verified delivery by the cheapest honest path: an open
   * session serves forward targets (skip-counted); refusal closes it
   * and falls back to a one-shot exact decode. */
  private async deliver(idx: number, gen: number, token: string,
      globalFrame?: number, skipSession = false)
      : Promise<NativeFrameResponse> {
    const mark = (s: string) => { document.title = `NF${this.owner}:${idx}:${s}`; };
    mark("d");
    if (this.sessOpenP && !skipSession) {
      mark("d-open");
      await NativeFrameSource.bounded(this.sessOpenP,
        NativeFrameSource.READ_BOUND_MS, "session open");
    }
    if (this.sessId && !skipSession) {
      const sid = this.sessId;
      try {
        mark("d-sread");
        const r = await NativeFrameSource.bounded(
          this.sessionRead(sid, idx, token),
          NativeFrameSource.READ_BOUND_MS, "session read");
        mark("d-sdone");
        return r;
      } catch {
        /* backward/jump refusal or dead decoder — the session cannot
         * serve this target; close it and fall through to one-shot. */
        this.closeSession(sid);
      }
    }
    if (this.dead) throw new Error("source disposed");
    const { w, h } = this.dims();
    mark("d-one");
    return NativeFrameSource.bounded(nativeFrame(this.projectId, {
      timeline_id: this.timelineId,
      timeline_revision: this.revision,
      representation: this.rep,
      source_frame: idx,
      global_frame: globalFrame,
      fps_num: this.fpsNum, fps_den: this.fpsDen,
      width: w, height: h,
      request_gen: gen,
      cancel_token: token,
    }), NativeFrameSource.READ_BOUND_MS, "native decode");
  }

  private openSession(anchor: number): Promise<void> {
    const { w, h } = this.dims();
    return nativeSessionOpen(this.projectId, {
      timeline_id: this.timelineId,
      timeline_revision: this.revision,
      representation: this.rep,
      source_frame: anchor,
      fps_num: this.fpsNum, fps_den: this.fpsDen,
      width: w, height: h,
    }).then((r) => {
      if (this.dead) {
        nativeSessionClose(this.projectId, r.sessionId);
        return;
      }
      this.sessId = r.sessionId;
      stats.sessions++;
    }).catch(() => { /* sessions are an optimization — honest
      fallback to one-shot delivery on any open failure */ })
      .finally(() => { this.sessOpenP = null; });
  }

  /** Serialized session read — the server's forward-only queue order
   * is preserved across superseded requests, and a cancellation
   * identity aborts a stale read inside the poll bound. */
  private sessionRead(sid: string, idx: number, token: string)
      : Promise<NativeFrameResponse> {
    const run = this.sessChain.then(() => {
      if (this.sessId !== sid || this.dead) {
        throw new Error("session superseded");
      }
      return nativeSessionFrame(this.projectId, sid, idx,
        undefined, token);
    });
    this.sessChain = run.catch(() => { /* chain keeps moving */ });
    return run;
  }

  private closeSession(sid: string | null = this.sessId): void {
    if (sid && this.sessId === sid) this.sessId = null;
    if (sid) nativeSessionClose(this.projectId, sid);
  }

  /** Segment-source frameAt — `n` is the absolute timeline frame and
   * `startFrame` maps it to the segment-local index (tl-frame-indexed
   * contract: segment frame j presents global startFrame+j). */
  async segmentFrameAt(
    n: number, gen: number, isCurrent: (g: number) => boolean,
    startFrame: number,
  ): Promise<FrameResult> {
    const j = n - startFrame;
    if (j < 0) {
      return { ok: false, verified: false,
        reason: `frame ${n} precedes the segment origin` };
    }
    return this.frameAt(j, 0, 0, gen, isCurrent, n);
  }

  /** No DOM element — the drawable IS the presented bitmap. */
  current(): Drawable | null { return this.last; }

  /** Delivered-bitmap probe: draw the last frame into the shared
   * scratch canvas and apply the SAME luma test as element probes —
   * 'black' reports a legitimately dark decoded frame, never a
   * starvation signature. 'blank' cannot occur (a delivered bitmap
   * is opaque). */
  paintProbe(): PaintProbe {
    const d = this.last;
    if (!d?.draw || d.w <= 0) return "notready";
    try {
      const c = document.createElement("canvas");
      c.width = 8; c.height = 4;
      const ctx = c.getContext("2d", { willReadFrequently: true });
      if (!ctx) return "notready";
      ctx.drawImage(d.draw, 0, 0, 8, 4);
      const px = ctx.getImageData(0, 0, 8, 4).data;
      let maxLum = 0;
      for (let i = 0; i < px.length; i += 4) {
        const l = 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
        if (l > maxLum) maxLum = l;
      }
      return maxLum > 12 ? "painted" : "black";
    } catch {
      return "notready";
    }
  }

  warm(seekS?: number): void {
    /* Pre-decode at the warm position — bounded by the same pending
     * and cache caps; errors are honest misses, never fatal. */
    if (this.dead || seekS == null) return;
    const idx = Math.max(0, Math.floor(seekS * this.fpsNum / this.fpsDen));
    if (this.cacheGet(idx)) return;
    void this.frameAt(idx, 0, 0, -1, () => true).catch(() => { /* */ });
  }

  dispose(): void {
    this.dead = true;
    if (this.inFlight) nativeCancel(this.projectId, this.inFlight);
    this.inFlight = null;
    this.closeSession();
    this.sessOpenP = null;
    for (const b of this.cache.values()) NativeFrameSource.deferClose(b);
    stats.cacheFrames -= this.cache.size;
    stats.cacheBytes -= this.cacheBytes;
    this.cache.clear();
    this.cacheLru = [];
    this.cacheBytes = 0;
    this.last = null;
    this.latePresent = null;
  }
}

/** Segment-bound adapter so the segment pool's (n, gen, isCurrent)
 * call shape maps onto the verified native delivery — segment frame
 * j presents absolute tl frame startFrame+j (same tl-frame-indexed
 * contract as SegmentFrameSource). */
export class NativeSegmentFrameSource {
  readonly owner: number;
  private inner: NativeFrameSource;
  latePresent: (() => void) | null = null;

  constructor(
    projectId: string, timelineId: string, segmentId: string,
    sha256: string | null, readonly startFrame: number,
    fpsNum: number, fpsDen: number, srcW: number, srcH: number,
    revision: number, profileH = 1080,
  ) {
    this.inner = new NativeFrameSource(projectId,
      { kind: "segment", segment_id: segmentId,
        sha256: sha256 ?? undefined },
      srcW, srcH, fpsNum, fpsDen, timelineId, revision, profileH);
    this.owner = this.inner.owner;
  }

  get verified(): boolean { return this.inner.verified; }
  set verified(v: boolean) { this.inner.verified = v; }

  frameAt(n: number, gen: number,
    isCurrent: (g: number) => boolean): Promise<FrameResult> {
    return this.inner.segmentFrameAt(n, gen, isCurrent, this.startFrame);
  }

  current(): Drawable | null { return this.inner.current(); }
  paintProbe(): PaintProbe { return this.inner.paintProbe(); }
  element(): null { return null; }
  warm(): void { /* sessions prewarm on demand — no-op */ }
  dispose(): void {
    this.inner.dispose();
    this.latePresent = null;
  }
}
