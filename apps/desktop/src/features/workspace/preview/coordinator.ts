/**
 * AVEP-P1-I12 — the shared preview coordinator (Package A/G).
 *
 * One instance per mounted player. Every request binds {project,
 * timeline, committed revision, generation}; stale or superseded
 * results are dropped before they can paint (G — revision safety).
 * Fidelity labels: 'schematic' | 'interactive — approximate' |
 * 'rendered proxy — unavailable' | 'final export — independent'.
 */
import type { Asset, TimelineDetail } from "../../../api/types";
import { apiFetch } from "../../../api/client";
import type {
  AssetPage, CoverageInterval, HybridMode, MediaProxy,
  PreviewCoverageDoc, PreviewSegment,
} from "../../../api/types";
import {
  admitTimeline, MAX_CANVAS_PX, MAX_VIDEO_SOURCES,
  type TimelineAdmission,
} from "./mediaCaps";
import {
  compositePlan, drawPlan, finalizeOp, previewCanvas,
  type CanvasSize, type Ctx2d, type DrawOp,
} from "./compositor";
import {
  ImageFrameSource, SegmentFrameSource, SourcePool,
  VideoFrameSource, rvfcSupported,
  type Drawable, type FrameResult, type FrameSource,
} from "./frameSource";
import {
  NativeFrameSource, NativeSegmentFrameSource, nativeStats,
} from "./nativeSource";
import { fitDims, programEnd, sourceMapping } from "./frameMap";
import { coveringSegment } from "./previewSegments";
import {
  SourceLatch, intervalAt, selectSource, type SourceDecision,
} from "./hybridSelect";
import {
  fetchCoverage, generatingFrames, obsoleteRequests, planPrefetch,
  type PrepStrategy,
} from "./hybridCoverage";

export type PreviewState =
  | "idle" | "loading" | "ready" | "playing" | "paused"
  | "buffering" | "stale" | "degraded" | "failed" | "unavailable";

export type FidelityLabel =
  | "schematic"
  | "interactive — approximate"
  | "interactive — approximate (unverified frame mapping)"
  | "rendered segment — engine-qualified"
  | "rendered segment — engine-qualified (unverified frame mapping)"
  | "rendered proxy — unavailable in this build"
  | "unavailable — requires rendered preview"
  | "final export — independent authority";

export interface CoordinatorHooks {
  onState?: (s: PreviewState) => void;
  onFidelity?: (f: FidelityLabel) => void;
  onDiagnostics?: (d: string[]) => void;
  /** A decoded frame is on the canvas (test/acceptance hook). */
  onPresented?: (n: number) => void;
}

export class PreviewCoordinator {
  private detail: TimelineDetail | null = null;
  private projectId = "";
  private admission: TimelineAdmission | null = null;
  private canvas: CanvasSize = { w: 0, h: 0 };
  private ctx: Ctx2d | null = null;
  private ops: DrawOp[] = [];
  private pool = new SourcePool(MAX_VIDEO_SOURCES, (clipId) => this.makeSource(clipId));
  private drawables = new Map<string, ReturnType<FrameSource["current"]>>();
  /** P-3 — proxy lifecycle rows for this project (all profiles).
   * Selection is explicit (`sourceProfile`); a clip whose chosen proxy
   * isn't servable draws as refused — never silently substituted. */
  private proxies: MediaProxy[] = [];
  /** null = Original; otherwise the selected proxy profile id. */
  private sourceProfile: string | null = null;
  /** P-4 — rendered-segment lifecycle rows for the bound timeline.
   * Rendered mode is explicit: when on, a ready segment covering the
   * requested frame decodes through SegmentFrameSource and replaces
   * the interactive composite wholesale (the segment already holds
   * the engine's composite — spatial, camera, fades, canonical
   * order). Uncovered frames keep the interactive path with its
   * honest 'approximate' label. */
  private segments: PreviewSegment[] = [];
  private renderedMode = false;
  /** Selected segment quality profile; null = any ready profile. */
  private segmentProfile: string | null = null;
  /** P-5 — the canonical `atomic-hybrid-preview/v1` coverage map at
   * the active quality, and the unified selection mode. When
   * `coverage` is null (fetch failed / not yet loaded) the legacy
   * P-4 path (explicit rendered toggle + per-clip proxy select)
   * applies unchanged — never a guessed classification. */
  private coverage: PreviewCoverageDoc | null = null;
  private hybridMode: HybridMode = "auto";
  /** The documented stabilization latch (hybridSelect) — holds a
   * decided source across a coverage interval during continuous
   * playback while it stays serviceable; upgrades only upward. */
  private latch = new SourceLatch();
  /** Bounded pool keyed on segment row id (at most 4 live segment
   * elements — larger than a playhead's adjacent-coverage working
   * set; eviction disposes element + object URL). */
  private segSources = new SourcePool<SegmentFrameSource
      | NativeSegmentFrameSource>(
    4, (id) => this.makeSegSource(id));
  /** Presented drawable of the segment currently painting, if any. */
  private segDrawable: Drawable | null = null;
  /* R1-B — verified presentation: a segment element can present to
   * the compositor (rVFC advancing, readyState 4, currentTime in
   * sync) while its drawImage bitmap stays transparent — the run-16
   * F11 signature. Such a row is presentation-broken for this
   * session: it is excluded from coverage selection (an alternate
   * verified representation — another profile's covering row, or the
   * honest unavailable/composite surface — must serve instead), its
   * source disposed, and never silently painted black. The set is
   * bounded by the segment row count and cleared whenever rows are
   * re-fetched or the quality/mode selection changes. */
  private segExcluded = new Set<string>();
  private segPaintMiss = 0;
  private segPaintMissId: string | null = null;
  private static readonly SEG_PAINT_MISS_LIMIT = 6;
  /** Canonical source geometry per clip (original probe dims) — the
   * transform contract NEVER uses decoded proxy dims (Package C: the
   * proxy representation must not change anchor/fit/framing). */
  private srcDims = new Map<string, { w: number; h: number }>();
  private assetsMeta: Record<string, { name: string; kind: string }> = {};
  /** Base diagnostics produced at attach (refused clips, bounds) —
   * proxy-state notices merge on top so selection changes can
   * recompute them without re-admitting the timeline. */
  private baseDiags: string[] = [];
  private gen = 0;
  /** Attach validity is a separate generation: proxy refreshes,
   * profile switches and frame requests bump `gen` to supersede
   * in-flight decodes, but they must NOT strand a mid-flight attach
   * in "loading" — only a newer attach or dispose supersedes it. */
  private attachGen = 0;
  private boundRevision = 0;
  private _state: PreviewState = "idle";
  private _fidelity: FidelityLabel = "schematic";
  private diagnostics: string[] = [];
  private disposed = false;
  private verifiedMode = true; // flips if any video lacks rVFC verify
  /* P6-N — native-assisted verified frame delivery: "off" keeps the
   * element runtime only; "prefer" decodes clip + segment sources
   * through the supervised FFmpeg path; "assist" keeps elements
   * primary but escalates a per-clip source to native delivery when
   * its element fails or its bitmap never lands (the F11/starvation
   * class) — escalation is sticky per source, never a hidden global
   * switch. */
  nativeMode: "off" | "prefer" | "assist" = "off";
  /* One in-flight native delivery during playback — a second tick
   * while it runs is an honest held frame, never a queue. */
  private nativePlayPending = false;
  /* P6-NQ — per-clip consecutive ticks where a playing element's
   * presented position sits far off the frame the clock requires:
   * a starved decoder paints 'painted' (luma cannot see staleness)
   * while its content is seconds stale. */
  private nativeDriftTicks = new Map<string, number>();
  private static readonly NATIVE_DRIFT_S = 0.5;
  private static readonly NATIVE_DRIFT_TICKS = 6;
  private srcSha = new Map<string, string>();

  constructor(private hooks: CoordinatorHooks = {}) {}

  get state(): PreviewState { return this._state; }
  get fidelity(): FidelityLabel { return this._fidelity; }
  get generation(): number { return this.gen; }
  get canvasSize(): CanvasSize { return this.canvas; }
  get programEndFrames(): number {
    return this.detail ? programEnd(this.detail) : 0;
  }
  /** The ops for the currently bound frame (tests/transport). */
  get currentOps(): DrawOp[] { return this.ops; }
  get currentDetail(): TimelineDetail | null { return this.detail; }
  /** P-3 — last-fetched proxy rows (player status surfaces). */
  get proxyRows(): MediaProxy[] { return this.proxies; }
  /** P-4 — last-fetched segment rows (player status surfaces). */
  get segmentRows(): PreviewSegment[] { return this.segments; }
  get isRenderedMode(): boolean { return this.renderedMode; }
  get activeSegmentProfile(): string | null { return this.segmentProfile; }
  /** Asset id → {name, kind} from the attach-time fetch (the proxies
   * panel labels rows with real names; nothing invented). */
  get assetMeta(): Record<string, { name: string; kind: string }> {
    return this.assetsMeta;
  }

  private setState(s: PreviewState) {
    if (this._state === s) return;
    this._state = s; this.hooks.onState?.(s);
  }
  private setFidelity(f: FidelityLabel) {
    if (this._fidelity === f) return;
    this._fidelity = f; this.hooks.onFidelity?.(f);
  }
  private isCurrent = (g: number) =>
    !this.disposed && g === this.gen && this.ctx !== null;
  private isAttachCurrent = (g: number) =>
    !this.disposed && g === this.attachGen && this.ctx !== null;

  private makeSource(clipId: string): FrameSource {
    const c = this.detail!.clips.find((x) => x.id === clipId)!;
    if (this.admission?.byClip[clipId]?.mode === "image") {
      return new ImageFrameSource(this.projectId, c.source_asset_id);
    }
    // P-3/P-5 — the active proxy selection binds the clip's ready
    // proxy blob (explicit select, or the unified decode profile
    // under a proxy-capable hybrid mode); frame indices/windows are
    // identical by contract.
    const px = this.proxyFor(c.source_asset_id);
    if (this.nativeMode === "prefer") {
      const nat = this.makeNative(clipId, px?.id ?? null);
      if (nat) return nat;
    }
    return new VideoFrameSource(this.projectId, c.source_asset_id,
      c.src_fps_num, c.src_fps_den, px?.id ?? null);
  }

  /** P6-N — a verified-delivery source for a clip's video asset
   * under the current decode tier; null when canonical source dims
   * are unknown (native delivery needs exact output geometry). */
  private makeNative(clipId: string,
    proxyId: string | null): NativeFrameSource | null {
    const c = this.detail!.clips.find((x) => x.id === clipId);
    const geo = c ? this.srcDims.get(clipId) : null;
    if (!c || !geo) return null;
    const profH = { p540: 540, p720: 720, p1080: 1080 }[
      this.effProfile()] ?? 1080;
    const pxRow = proxyId
      ? this.proxies.find((p) => p.id === proxyId) : null;
    return new NativeFrameSource(this.projectId,
      pxRow
        ? { kind: "proxy", proxy_id: pxRow.id,
            sha256: pxRow.proxy_sha256 ?? undefined }
        : { kind: "original", asset_id: c.source_asset_id,
            sha256: this.srcSha.get(clipId) },
      geo.w, geo.h, c.src_fps_num, c.src_fps_den,
      this.detail!.id, this.boundRevision, profH);
  }

  /** P6-N — the live decode path per pooled clip ("native" |
   * "element" | "image"); read-only, for the hybrid-runtime surface. */
  decodePaths(): Record<string, string> {
    const out: Record<string, string> = {};
    for (const c of this.detail?.clips ?? []) {
      const s = this.pool.peek(c.id);
      if (s) out[c.id] = s instanceof NativeFrameSource ? "native"
        : s instanceof ImageFrameSource ? "image" : "element";
    }
    return out;
  }

  /** P6-N — switch the decode-path mode. Pool contents are disposed
   * so a parked element never presents under native preference and
   * vice versa; callers re-request the current frame. */
  setNativeMode(mode: "off" | "prefer" | "assist"): void {
    if (this.nativeMode === mode) return;
    this.nativeMode = mode;
    this.gen++;
    this.pool.disposeAll();
    this.drawables.clear();
    this.segSources.disposeAll();
    this.segDrawable = null;
    this.nativeDriftTicks.clear();
  }

  private makeSegSource(rowId: string, forceNative = false)
      : SegmentFrameSource | NativeSegmentFrameSource {
    const row = this.segments.find((r) => r.id === rowId);
    if (!row) throw new Error(`segment row ${rowId} is no longer listed`);
    if (this.nativeMode === "prefer" || forceNative) {
      return new NativeSegmentFrameSource(
        this.projectId, row.timeline_id, row.id,
        row.segment_sha256, row.start_frame, row.fps_num, row.fps_den,
        row.width ?? this.canvas.w, row.height ?? this.canvas.h,
        this.boundRevision,
        { p540: 540, p720: 720, p1080: 1080 }[row.profile] ?? 1080);
    }
    return new SegmentFrameSource(
      this.projectId, row.timeline_id, row.id,
      row.start_frame, row.fps_num, row.fps_den);
  }

  /** P-5 — the effective hybrid quality profile id (null selection
   * means the canonical default "p720"). */
  private effProfile(): string {
    return this.segmentProfile ?? "p720";
  }

  /** P-5 — the source decision for global frame `n` under the
   * unified mode. With a loaded coverage map this is the latched
   * deterministic rule; without it, the legacy P-4 semantics apply
   * (explicit rendered toggle → covering segment, else composite). */
  /** R1-B — segment rows minus the presentation-broken exclusions;
   * every coverage lookup runs through this so a failed-presenting
   * row can never be re-adopted. */
  private liveSegments(): PreviewSegment[] {
    return this.segExcluded.size === 0 ? this.segments
      : this.segments.filter((r) => !this.segExcluded.has(r.id));
  }

  private decisionFor(n: number): SourceDecision {
    if (this.coverage) {
      return this.latch.resolve(
        this.coverage.intervals, n, this.hybridMode);
    }
    if (this.renderedMode) {
      const seg = coveringSegment(this.liveSegments(), n,
        this.segmentProfile);
      if (seg) {
        return { source: "rendered", reason: "rendered mode" };
      }
    }
    return { source: "original", reason: "interactive composite" };
  }

  /** P-5 — the unified selection mode. Mode changes re-decide every
   * pending frame: pooled segment elements and cached composites
   * are invalidated and the latch resets so the new preference is
   * evaluated fresh. */
  setMode(mode: HybridMode): void {
    if (this.hybridMode === mode) return;
    this.hybridMode = mode;
    this.renderedMode = mode === "rendered";
    this.latch.reset();
    this.gen++;
    this.segSources.disposeAll();
    this.segDrawable = null;
    this.segExcluded.clear();
    this.segPaintMiss = 0;
    this.segPaintMissId = null;
    this.nativeDriftTicks.clear();
    this.refreshDiagnostics();
  }

  get mode(): HybridMode { return this.hybridMode; }
  /** P-5 — the active coverage map (player status/strip surfaces). */
  get coverageDoc(): PreviewCoverageDoc | null { return this.coverage; }
  /** The decided source for a frame — status surfaces only (the
   * transport consults the same path it plays through). */
  sourceFor(n: number): SourceDecision { return this.decisionFor(n); }
  /** P-5 — the canonical intervals at the active quality. */
  get coverageIntervals(): CoverageInterval[] {
    return this.coverage?.intervals ?? [];
  }

  /** The ready segment serving absolute tl frame `n` under the
   * decided source — null unless the selection resolved to
   * `rendered` (legacy path: rendered mode + covering segment). */
  /** R1-B — the serving cover for `n`: the bound-profile pick, then
   * an any-profile fallback ONLY when the bound-profile cover was
   * excluded as presentation-broken. A simply-missing profile row
   * still never substitutes (the quality contract stands). */
  private servingSegment(n: number): PreviewSegment | null {
    const rows = this.liveSegments();
    const prof = this.coverage ? this.effProfile() : this.segmentProfile;
    let seg = coveringSegment(rows, n, prof);
    if (!seg && this.coverage) {
      const broken = this.segments.some((r) =>
        this.segExcluded.has(r.id)
        && r.start_frame <= n && n < r.end_frame
        && r.profile === this.effProfile());
      if (broken) seg = coveringSegment(rows, n, null);
    }
    return seg;
  }

  segmentFor(n: number): PreviewSegment | null {
    if (this.decisionFor(n).source !== "rendered") return null;
    return this.servingSegment(n);
  }

  /** P-4/P-5 — toggle rendered-segment mode (legacy surface maps to
   * the unified mode). Disposes pooled segment elements and
   * invalidates in-flight work; the caller re-requests the current
   * frame. */
  setRenderedMode(on: boolean): void {
    this.setMode(on ? "rendered"
      : (this.sourceProfile ? "proxy" : "original"));
  }

  /** P-4/P-5 — select the serving quality profile (null = any
   * ready). Under a loaded coverage map the profile change is
   * followed by `refreshCoverage()` — classification is per-profile
   * and the caller re-fetches before re-requesting. */
  setSegmentProfile(profile: string | null): void {
    if (this.segmentProfile === profile) return;
    this.segmentProfile = profile;
    this.latch.reset();
    if (!this.renderedMode && !this.coverage) return;
    this.gen++;
    this.segSources.disposeAll();
    this.segDrawable = null;
    this.segExcluded.clear();
    this.segPaintMiss = 0;
    this.segPaintMissId = null;
    this.nativeDriftTicks.clear();
    this.refreshDiagnostics();
  }

  /** P-5 — re-pull the canonical coverage map at the active quality
   * (revision change, profile change, post-refresh). A fresh map
   * feeds the latch on the next decide — deliberately NOT reset:
   * an already-held serviceable source survives refresh (bounded
   * mid-interval churn), only strictly-better verified coverage may
   * upgrade it. */
  async refreshCoverage(): Promise<PreviewCoverageDoc | null> {
    if (this.disposed || !this.ctx || !this.detail) return null;
    this.coverage = await fetchCoverage(
      this.projectId, this.detail.id, this.effProfile());
    this.refreshDiagnostics();
    return this.coverage;
  }

  /** P-5 — bounded playhead-aware prefetch (Package D). Runs the
   * canonical plan against the loaded coverage and issues each
   * request through the GOVERNED `timeline.preview.render` commit
   * path — the same governed command the render button uses, never
   * an unmediated route. Bounded: the plan's finite limits + the
   * backend admission bounds cap all automatic work; failed/stale
   * rows are never auto-retried. Caller supplies the playhead;
   * invocations are throttled by the caller (attach / refresh /
   * mode change / transport transitions — not per-frame). */
  /** Auto-issued prefetch requests pending a row observation — the
   * governed commit admits concurrent identical requests (bounded by
   * the queue caps), so the client must not plan a second identical
   * request before the first's generating row lands. Keys prune on
   * refreshSegments once a covering row exists to govern the plan. */
  private issuedPrefetch = new Set<string>();
  /** Issued request key → the generating row's job id (filled from
   * refreshSegments rows) — the obsolete-cancellation handle. */
  private issuedJobs = new Map<string, string>();
  /** P-6 — the active preparation strategy (adaptive default; the
   * coverage doc's surface governs the valid set). */
  private prepStrategy: PrepStrategy = "adaptive";

  /** P-6 — switch the preparation strategy. `off` stops automatic
   * preparation; a fresh invocation applies the new window. */
  setPreparationStrategy(s: PrepStrategy): void {
    if (this.prepStrategy === s) return;
    this.prepStrategy = s;
    if (s === "off") this.issuedPrefetch.clear();
  }
  get preparationStrategy(): PrepStrategy { return this.prepStrategy; }

  /** P-6 — preparation status for the player surfaces: outstanding
   * auto-request keys (+ their generating job ids where known),
   * generating rows at the active quality, and their frame totals
   * (read-only; the job list is the authority). */
  preparationStatus(): {
    strategy: PrepStrategy;
    issued: number;
    issuedRequests: string[];
    issuedJobs: string[];
    generatingRows: number;
    generatingFrames: number;
  } {
    const gen = this.segments.filter((r) =>
      r.status === "generating" && r.profile === this.effProfile());
    return {
      strategy: this.prepStrategy,
      issued: new Set([...this.issuedPrefetch,
        ...this.issuedJobs.keys()]).size,
      issuedRequests: [...this.issuedPrefetch],
      issuedJobs: [...this.issuedJobs.values()],
      generatingRows: gen.length,
      generatingFrames: gen.reduce(
        (a, r) => a + (r.end_frame - r.start_frame), 0),
    };
  }

  /** P-6 — direction-aware bounded prefetch. `direction` mirrors the
   * caller's travel (+1 forward play, -1 reverse scrub, 0 paused).
   * Before planning, issued requests that fell wholly outside the
   * active preparation window are cancelled through the governed
   * job-cancel path (obsolete-request cancellation — reprioritized,
   * never left running). */
  maybePrefetch(playhead: number,
                requestSegment: (start: number, end: number)
                  => Promise<unknown>,
                direction = 0): void {
    if (!this.coverage) return;
    const lim = this.coverage.limits;
    const windowLim = {
      lookahead: lim.prefetch_lookahead_frames,
      // A doc predating the P-6 contract has no back margin — a 0
      // bound degrades the paused window to the fixed-window shape,
      // never to an unbounded one.
      backMargin: lim.prefetch_back_margin_frames ?? 0,
    };
    // Obsolete-request cancellation: an issued request that no longer
    // intersects the active window is reprioritized away — cancel its
    // job when one is known, then drop the key so a re-entry plans
    // fresh. The union covers requests still awaiting their first row
    // AND requests whose generating row already landed (its job is
    // still cancellable through the governed path).
    const issuedKeys = new Set(
      [...this.issuedPrefetch, ...this.issuedJobs.keys()]);
    for (const r of obsoleteRequests(
      [...issuedKeys].map((k) => {
        const [s, e] = k.split("-").map(Number);
        return { start_frame: s, end_frame: e };
      }), playhead, direction, this.prepStrategy, windowLim)) {
      const key = `${r.start_frame}-${r.end_frame}`;
      const jid = this.issuedJobs.get(key);
      if (jid) {
        apiFetch(`/api/jobs/${jid}/cancel`, { method: "POST" })
          .catch(() => { /* cancel refusal — job state stays honest */ });
        this.issuedJobs.delete(key);
      }
      this.issuedPrefetch.delete(key);
    }
    if (this.prepStrategy === "off") return;
    const reqs = planPrefetch(this.hybridMode,
      this.coverage.intervals, playhead, {
        lookahead: lim.prefetch_lookahead_frames,
        maxAuto: lim.max_auto_requests,
        maxSegmentFrames: lim.max_segment_frames,
        backMargin: lim.prefetch_back_margin_frames ?? 0,
      }, generatingFrames(this.segments, this.effProfile()),
      direction, this.prepStrategy);
    for (const r of reqs) {
      const key = `${r.start_frame}-${r.end_frame}`;
      if (this.issuedPrefetch.has(key)
          || [...this.issuedPrefetch].some((k) => {
            const [s, e] = k.split("-").map(Number);
            return s < r.end_frame && e > r.start_frame;
          })) continue;
      this.issuedPrefetch.add(key);
      /* P6-R/R2 — bind the cancellable job id AT COMMIT time, not at
       * row-observation time: the obsolete pass drops a prefetch key
       * whose window moved on — if the generating row has not been
       * seen yet the job id is lost and the job runs to completion
       * uncancelled (run-27: cancel check found a still-running
       * auto job with cancel_requested=0). A commit resolving after
       * the span went obsolete cancels its job immediately; one that
       * lands while the span is still wanted records the id so a
       * LATER obsolete pass can cancel through the governed path. */
      void requestSegment(r.start_frame, r.end_frame).then((res) => {
        const jid = (res as { jobId?: string | null } | null
          | undefined)?.jobId ?? null;
        if (!jid) return;
        const wanted = [...this.issuedPrefetch, ...this.issuedJobs.keys()]
          .some((k) => {
            const [s, e] = k.split("-").map(Number);
            return s < r.end_frame && e > r.start_frame;
          });
        if (wanted) {
          const prev = this.issuedJobs.get(key);
          if (prev && prev !== jid) {
            apiFetch(`/api/jobs/${prev}/cancel`, { method: "POST" })
              .catch(() => { /* superseded render — cancel */ });
          }
          this.issuedJobs.set(key, jid);
        } else {
          apiFetch(`/api/jobs/${jid}/cancel`, { method: "POST" })
            .catch(() => { /* cancel refusal — state stays honest */ });
        }
      }).catch(() => { /* governed refusal — visible in job state */ });
    }
  }

  /** P-6 — cancel every outstanding automatic preparation request
   * (the governed cancel path per generating job; manual renders are
   * untouched — only requests this coordinator issued). */
  cancelPreparation(): void {
    for (const jid of new Set(this.issuedJobs.values())) {
      apiFetch(`/api/jobs/${jid}/cancel`, { method: "POST" })
        .catch(() => { /* */ });
    }
    this.issuedPrefetch.clear();
    this.issuedJobs.clear();
  }

  /** Prune issued-prefetch keys once a real row covers the request —
   * from then on the row's own status governs the plan. A covering
   * GENERATING row records its job id under the request key, so an
   * obsolete-plan or explicit cancellation still reaches the governed
   * job-cancel path even after the dedupe key prunes (P-6); once the
   * job's row leaves 'generating' the association drops — a terminal
   * job has nothing to cancel. */
  private pruneIssued(rows: PreviewSegment[]): void {
    for (const key of [...this.issuedPrefetch]) {
      const [s, e] = key.split("-").map(Number);
      const cover = rows.find((r) => r.profile === this.effProfile()
        && r.start_frame <= s && r.end_frame >= e);
      if (!cover) continue;
      this.issuedPrefetch.delete(key);
      if (cover.status === "generating" && cover.job_id) {
        const prev = this.issuedJobs.get(key);
        if (prev && prev !== cover.job_id) {
          apiFetch(`/api/jobs/${prev}/cancel`, { method: "POST" })
            .catch(() => { /* orphaned job — governed cancel */ });
        }
        this.issuedJobs.set(key, cover.job_id);
      }
    }
    for (const [key, jid] of [...this.issuedJobs]) {
      const row = rows.find((r) => r.job_id === jid);
      /* A commit-bound job id must survive until its row appears —
       * dropping a not-yet-observed mapping loses the cancellable
       * and strands the running job (same gap as run-27). Only a
       * row that exists AND left 'generating' means the job reached
       * a terminal state — nothing left to cancel. */
      if (row && row.status !== "generating") {
        this.issuedJobs.delete(key);
      }
    }
  }

  /** P-4 — re-pull segment rows after lifecycle changes (job
   * completion, clear). Ready-set changes recycle pooled sources so
   * nothing decodes a revoked blob. */
  async refreshSegments(rows?: PreviewSegment[]): Promise<void> {
    if (this.disposed || !this.ctx || !this.detail) return;
    if (rows) {
      this.segments = rows;
      this.pruneIssued(rows);
    } else {
      try {
        const res = await apiFetch<{ segments?: PreviewSegment[] }>(
          `/api/projects/${this.projectId}/timelines/${this.detail.id}`
          + "/preview-segments");
        this.segments = res.segments ?? [];
        this.pruneIssued(this.segments);
      } catch { /* keep last-known rows; diagnostics stay honest */ }
    }
    if (this.renderedMode) {
      this.gen++;
      this.segSources.disposeAll();
      this.segDrawable = null;
      this.segExcluded.clear();
      this.segPaintMiss = 0;
      this.segPaintMissId = null;
    this.nativeDriftTicks.clear();
      this.nativeDriftTicks.clear();
    }
    this.refreshDiagnostics();
  }

  /** The servable proxy row for one asset under the current decode
   * profile — 'ready' + file_url only (the list route already
   * rewrites stale/missing rows out of 'ready'). */
  private proxyFor(assetId: string): MediaProxy | null {
    const prof = this.decodeProf;
    if (!prof) return null;
    return this.proxies.find((p) =>
      p.asset_id === assetId && p.profile === prof
      && p.status === "ready" && p.file_url) ?? null;
  }

  /** Status text for an asset's selected-profile row ('none' when no
   * row exists at all) — the honest selector/diagnostic label. */
  private proxyStatusFor(assetId: string): string {
    if (!this.sourceProfile) return "original";
    const row = this.proxies.find((p) =>
      p.asset_id === assetId && p.profile === this.sourceProfile);
    return row ? row.status : "missing";
  }

  /** The composite's current decode tier — flips only when the
   * per-frame decision changes (never per-op). E2-D retention: a
   * flip no longer disposes pooled elements — the other tier's
   * sources stay pooled-but-parked (paused, rep-invisible, inside
   * the same MAX_VIDEO_SOURCES bound) so a flip back reuses a warm
   * decoder instead of paying a full cold reacquire. Sources of the
   * wrong tier are dropped lazily on access; real lifecycle events
   * (profile select, proxy refresh, dispose) still disposeAll. */
  private compositeSource: "original" | "proxy" | null = null;
  /** The proxy profile decode-tier sources bind (explicit select or
   * the unified quality under a 'proxy' decision); null = original. */
  private decodeProf: string | null = null;

  /** Resolve the composite decode tier for this frame's decision;
   * on a flip the pooled elements pause in place (parked) rather
   * than being disposed. Explicit sourceProfile stays the sticky
   * override (refused semantics preserved). */
  private compositeDecode(decision: SourceDecision): string | null {
    const want: "original" | "proxy" = this.sourceProfile
      ? "proxy"
      : (decision.source === "proxy" ? "proxy" : "original");
    if (this.compositeSource !== want) {
      this.compositeSource = want;
      this.pool.forEach((s) => {
        if (s instanceof VideoFrameSource) {
          try { s.element()?.pause(); } catch { /* parked */ }
        }
      });
      this.drawables.clear();
    }
    this.decodeProf = this.sourceProfile
      ?? (want === "proxy" ? this.effProfile() : null);
    return this.decodeProf;
  }

  /** P6-R — read-only: clipId → bound drawable's element testid, so
   * the harness can see WHICH element the composite paints when a
   * canvas read fails. */
  boundDrawableTestIds(): [string, string | null][] {
    return [...this.drawables].map(([clipId, d]) => [
      clipId,
      d?.draw instanceof HTMLVideoElement
        ? d.draw.getAttribute("data-testid")
        : d?.draw instanceof ImageBitmap ? "native-bitmap" : null,
    ]);
  }

  /** A drawable whose video element was detached (its source disposed
   * after the drawable was captured) can only ever paint the stale
   * last-presented frame — treat it as absent so the paint path drops
   * it instead of freezing the canvas on a dead element. Image
   * drawables are never DOM-attached — the check is video-only. */
  private liveDrawable(d: Drawable | null | undefined): Drawable | null {
    if (d?.draw instanceof HTMLVideoElement && !d.draw.isConnected) {
      return null;
    }
    return d ?? null;
  }

  /** A pooled source for the CURRENT decode tier: a same-tier
   * parked source restores warm; a wrong-tier source is dropped and
   * recreated — never presented under the wrong representation. */
  private srcFor(clipId: string): FrameSource {
    const s = this.pool.peek(clipId);
    const wrongTier = (s instanceof VideoFrameSource
        && s.rep !== this.compositeSource)
      || (s instanceof NativeFrameSource
        && s.repKind !== this.compositeSource);
    if (wrongTier) this.pool.remove(clipId);
    return this.pool.get(clipId);
  }

  /** Ops where the selected representation exists. Under an explicit
   * proxy selection a clip without a servable proxy becomes
   * 'refused' (the striped placeholder) — reported, never swapped
   * back to the original. Under a hybrid 'proxy' decision the same
   * verified rows decode, but a missing row falls back to the
   * original bitmap (the interval already classified it faithful —
   * an absent row is a transient, not a preference violation). */
  private applySelection(ops: DrawOp[], prof: string | null): DrawOp[] {
    if (!prof) return ops;
    const refuse = this.sourceProfile != null;
    return ops.map((op) => {
      if (op.kind !== "clip") return op;
      const c = this.detail!.clips.find((x) => x.id === op.clipId)!;
      const row = this.proxies.find((p) =>
        p.asset_id === c.source_asset_id && p.profile === prof
        && p.status === "ready" && p.file_url);
      if (row) return op;
      return refuse ? { ...op, kind: "refused" as const } : op;
    });
  }

  /** Recompute surfaced diagnostics: base attach notices + one
   * honest line per clip whose selected proxy can't serve. */
  private refreshDiagnostics() {
    const pxDiags: string[] = [];
    if (this.sourceProfile && this.detail) {
      const seen = new Set<string>();
      for (const c of this.detail.clips) {
        if (seen.has(c.source_asset_id)) continue;
        seen.add(c.source_asset_id);
        const st = this.proxyStatusFor(c.source_asset_id);
        if (st !== "ready") {
          pxDiags.push(
            `proxy ${this.sourceProfile} for asset `
            + `${c.source_asset_id.slice(-6)} is ${st} — select `
            + `Original or generate/regenerate`);
        }
      }
    }
    this.diagnostics = [...this.baseDiags, ...pxDiags];
    this.hooks.onDiagnostics?.(this.diagnostics);
  }

  /** P-3 — switch the decoded representation. Disposes pooled
   * elements + cached drawables and invalidates in-flight work; the
   * caller re-requests the current frame. Same logical timeline
   * frame, same canonical geometry — only the decoded bitmap source
   * changes. Never called with an in-flight playback: the surface
   * pauses first. */
  setSourceProfile(profile: string | null): void {
    if (this.sourceProfile === profile) return;
    this.sourceProfile = profile;
    this.gen++;
    this.pool.disposeAll();
    this.drawables.clear();
    this.refreshDiagnostics();
  }

  /** P-3 — re-pull proxy rows after lifecycle changes (job progress,
   * regeneration, deletion); callers that already fetched pass them
   * in. Ready-set changes recycle pooled sources so nothing decodes
   * a revoked blob. */
  async refreshProxies(rows?: MediaProxy[]): Promise<void> {
    if (this.disposed || !this.ctx) return;
    if (rows) {
      this.proxies = rows;
    } else {
      try {
        const res = await apiFetch<{ proxies?: MediaProxy[] }>(
          `/api/projects/${this.projectId}/proxies`);
        this.proxies = res.proxies ?? [];
      } catch { /* keep last-known rows; diagnostics stay honest */ }
    }
    this.gen++;
    this.pool.disposeAll();
    this.drawables.clear();
    this.refreshDiagnostics();
  }

  /** Attach a canvas and committed detail. Re-attach on revision
   * change invalidates every in-flight request and cached drawable —
   * committed state only; pending UCC edits never enter the plan. */
  async attach(
    ctx: Ctx2d | null, detail: TimelineDetail, projectId: string,
  ): Promise<void> {
    this.gen++;
    this.attachGen++;
    const g = this.attachGen;
    this.ctx = ctx; this.detail = detail; this.projectId = projectId;
    this.boundRevision = detail.revision;
    this.ops = []; this.drawables.clear();
    if (!ctx) { this.setState("idle"); return; }
    this.setState("loading");
    this.diagnostics = []; this.baseDiags = [];
    try {
      // One asset-metadata fetch per attach — probe fields drive
      // admission; nothing is invented. Proxy rows ride alongside:
      // they only matter when the user selects a proxy profile.
      const [page, px, sg, cov] = await Promise.all([
        apiFetch<AssetPage>(
          `/api/projects/${projectId}/assets?limit=500`),
        apiFetch<{ proxies?: MediaProxy[] }>(
          `/api/projects/${projectId}/proxies`)
          .catch(() => ({ proxies: [] as MediaProxy[] })),
        apiFetch<{ segments?: PreviewSegment[] }>(
          `/api/projects/${projectId}/timelines/${detail.id}`
          + "/preview-segments")
          .catch(() => ({ segments: [] as PreviewSegment[] })),
        fetchCoverage(projectId, detail.id, this.effProfile()),
      ]);
      if (!this.isAttachCurrent(g)) return;
      this.proxies = px.proxies ?? [];
      this.segments = sg.segments ?? [];
      this.segExcluded.clear();
      this.segPaintMiss = 0;
      this.segPaintMissId = null;
    this.nativeDriftTicks.clear();
      this.nativeDriftTicks.clear();
      this.coverage = cov;
      const assets: Record<string, Asset> = {};
      this.assetsMeta = {};
      for (const a of page.items) {
        assets[a.id] = a;
        this.assetsMeta[a.id] = { name: a.name, kind: a.kind };
      }
      this.srcDims.clear();
      this.srcSha.clear();
      for (const c of detail.clips) {
        const a = assets[c.source_asset_id];
        if (a?.sha256) this.srcSha.set(c.id, a.sha256);
        const p = (a?.media_json?.probe ?? {}) as
          { width?: number; height?: number };
        if (p.width && p.height) {
          this.srcDims.set(c.id, { w: p.width, h: p.height });
        }
      }
      this.admission = admitTimeline(detail, assets);
      this.baseDiags = this.admission.refused.flatMap(
        (id) => this.admission!.byClip[id].reasons);
      if (!this.admission.rateOk) {
        this.baseDiags.unshift(this.admission.rateReason!);
        this.refreshDiagnostics();
        this.setFidelity("interactive — approximate");
        this.setState("unavailable");
        return;
      }
      this.canvas = previewCanvas(detail, (c) => {
        const a = assets[c.source_asset_id];
        const p = (a?.media_json?.probe ?? {}) as
          { width?: number; height?: number };
        return p.width && p.height ? { w: p.width, h: p.height } : null;
      });
      if (this.canvas.w * this.canvas.h > MAX_CANVAS_PX) {
        this.setState("unavailable");
        this.baseDiags.push(
          `canvas ${this.canvas.w}×${this.canvas.h} exceeds the `
          + `${MAX_CANVAS_PX}-pixel preview bound`);
        this.refreshDiagnostics();
        return;
      }
      this.verifiedMode = rvfcSupported();
      this.setFidelity(this.admission.hasVisual
        ? (this.verifiedMode ? "interactive — approximate"
          : "interactive — approximate (unverified frame mapping)")
        : "schematic");
      this.setState(this.admission.refused.length
        ? "degraded" : "ready");
      this.refreshDiagnostics();
    } catch (e) {
      if (!this.isAttachCurrent(g)) return;
      this.diagnostics.push(`preview load failed: ${(e as Error).message}`);
      this.hooks.onDiagnostics?.(this.diagnostics);
      this.setState("failed");
    }
  }

  /** Mark current bound state stale (timeline revision moved without
   * re-attach — caller re-attaches with the new detail). */
  markStale(): void {
    if (this._state !== "idle") this.setState("stale");
  }

  /** Render output frame n into the bound canvas. Latest-request-wins:
   * an older generation never paints after a newer request. Returns
   * the painted frame or null when superseded/failed. */
  async requestFrame(n: number, playbackHint = false)
      : Promise<number | null> {
    const ctx = this.ctx, detail = this.detail, ad = this.admission;
    if (!ctx || !detail || !ad || !ad.rateOk || this.disposed) {
      return null;
    }
    if (detail.revision !== this.boundRevision) {
      this.markStale(); return null;
    }
    this.gen++;
    const g = this.gen;
    // P-4/P-5 — a decided-rendered frame decodes the ready segment:
    // the engine's composite paints directly (verified presented-
    // frame identity); per-clip ops never run on covered frames.
    const decision = this.decisionFor(n);
    /* R1-B — the serving cover, with bounded recovery: a verified
     * element whose presented frame never reaches the canvas bitmap
     * (probe 'blank') is presentation-broken — exclude the row and
     * retry the next covering row (bounded: each exclusion is once
     * and permanent for the session, so the loop cannot cycle). */
    let seg = decision.source === "rendered"
      ? this.servingSegment(n)
      : null;
    while (seg) {
      const ssrc = this.segSources.get(seg.id);
      /* Slow `seeked` landings still repaint — the element's real
       * presented frame must reach the canvas once it exists. */
      ssrc.latePresent = () => {
        if (this.isCurrent(g) && this.segDrawable) {
          this.drawSegment(this.segDrawable);
        }
      };
      let res: FrameResult;
      try {
        res = await ssrc.frameAt(n, g, this.isCurrent);
      } catch (e) {
        res = { ok: false, verified: false,
          reason: (e as Error).message };
      }
      if (!this.isCurrent(g)) return null;
      if (!res.ok) {
        this.diagnostics.push(
          `segment ${seg.id.slice(-6)} frame ${n}: ${res.reason}`);
        this.setState("failed");
        this.hooks.onDiagnostics?.(this.diagnostics);
        return null;
      }
      if (res.verified === true && ssrc.paintProbe() === "blank") {
        this.diagnostics.push(
          `segment ${seg.id.slice(-6)} presents but its frame never`
          + " reaches the canvas — excluding this element");
        this.hooks.onDiagnostics?.(this.diagnostics);
        this.segExcluded.add(seg.id);
        this.segSources.remove(seg.id);
        this.segDrawable = null;
        seg = this.servingSegment(n);
        continue;
      }
      if (res.verified === false) {
        this.setFidelity(
          "rendered segment — engine-qualified (unverified frame mapping)");
      } else {
        this.setFidelity("rendered segment — engine-qualified");
      }
      this.segDrawable = res.drawable ?? null;
      this.ops = [];
      this.drawSegment(res.drawable ?? null);
      this.hooks.onPresented?.(n);
      return n;
    }
    this.segDrawable = null;
    // P-5 — honest fidelity per decision: a rendered-required frame
    // with no verified coverage is the explicit unavailable state,
    // never a silently approximated composite (the composite still
    // paints its decodable content — the label + coverage strip are
    // the honest mark). Otherwise restore the interactive label
    // (a rendered/unavailable claim must not linger on composited
    // frames).
    if (decision.source === "unavailable"
        || decision.source === "rendered") {
      /* 'rendered' with no serving cover means every covering row
       * was excluded as presentation-broken — the composite still
       * paints its decodable content but the required representation
       * is honestly declared unavailable, never silently swapped. */
      this.setFidelity("unavailable — requires rendered preview");
    } else {
      this.setFidelity(ad.hasVisual
        ? (this.verifiedMode ? "interactive — approximate"
          : "interactive — approximate (unverified frame mapping)")
        : "schematic");
    }
    const prof = this.compositeDecode(decision);
    const ops = this.applySelection(compositePlan(detail, ad, n),
      prof);
    // Decode each op's frame (sequential keeps source count bounded;
    // superseded work drops at each await).
    for (const op of ops) {
      if (op.kind !== "clip") continue;
      if (!this.isCurrent(g)) return null;
      const src = this.srcFor(op.clipId);
      /* Slow `seeked` landings still repaint — a cold source whose
       * verify bound expires mid-seek must not freeze the pre-seek
       * composite on the canvas. */
      src.latePresent = () => {
        const c = this.ctx;
        if (!c || !this.isCurrent(g) || !this.ops.length) return;
        drawPlan(c, this.ops,
          (o) => this.liveDrawable(this.drawables.get(o.clipId))
            ?? this.liveDrawable(
              this.pool.peek(o.clipId)?.current() ?? null),
          this.canvas);
      };
      let res: FrameResult;
      try {
        res = src instanceof NativeFrameSource
          ? await src.frameAt(
              op.frameIdx, op.winLo, op.winHi, g, this.isCurrent, n,
              playbackHint)
          : await src.frameAt(
              op.frameIdx, op.winLo, op.winHi, g, this.isCurrent);
      } catch (e) {
        // e.g. a selected proxy's blob vanished server-side after the
        // row was listed — honest decode failure, never silent.
        res = { ok: false, verified: false,
          reason: (e as Error).message };
      }
      /* P6-N assist — an element that failed outright, returned an
       * UNVERIFIED frame (starved pipeline: `seeked` never proved
       * identity — the drawn content can be a stale held frame),
       * or verified yet still delivers a TRANSPARENT bitmap (the
       * F11/starved-slot signature) escalates to verified native
       * delivery for this clip, sticky in the pool. 'black' alone
       * never escalates — an opaque dark frame can be legitimate
       * content (P6-F15); the native path resolves the ambiguity by
       * actually delivering. */
      if (this.nativeMode === "assist"
          && src instanceof VideoFrameSource
          && this.admission?.byClip[op.clipId]?.mode !== "image"
          && (!res.ok || res.verified === false
            || (res.verified && src.paintProbe() === "blank"))) {
        const nat = this.makeNative(op.clipId,
          this.proxyFor(
            this.detail!.clips.find((x) => x.id === op.clipId)!
              .source_asset_id)?.id ?? null);
        if (nat) {
          /* put() refuses to displace a pooled source — the starved
           * element must be removed first or the native source is
           * disposed on the spot and the escalation silently no-ops. */
          const why = !res.ok ? "failed"
            : res.verified === false ? "unverified" : "blank";
          this.diagnostics.push(
            `clip ${op.clipId.slice(-6)} element ${why}`
            + " — escalating to verified native delivery");
          this.hooks.onDiagnostics?.(this.diagnostics);
          this.pool.remove(op.clipId);
          this.pool.put(op.clipId, nat);
          try {
            res = await nat.frameAt(
              op.frameIdx, op.winLo, op.winHi, g, this.isCurrent, n);
          } catch (e) {
            res = { ok: false, verified: false,
              reason: (e as Error).message };
          }
        }
      }
      if (!this.isCurrent(g)) return null;
      if (!res.ok) {
        this.diagnostics.push(
          `frame ${op.frameIdx} of clip ${op.clipId}: ${res.reason}`);
        this.setState("failed");
        this.hooks.onDiagnostics?.(this.diagnostics);
        return null;
      }
      if (res.verified === false) {
        this.verifiedMode = false;
        this.setFidelity(
          "interactive — approximate (unverified frame mapping)");
      }
      this.drawables.set(op.clipId, res.drawable ?? null);
    }
    if (!this.isCurrent(g)) return null;
    // Finalize geometry with CANONICAL source dims (a proxy's smaller
    // bitmap must not move anchor/fit/framing — Package C), then paint.
    const clipById = new Map(detail.clips.map((c) => [c.id, c]));
    const finalOps = ops.map((op) => {
      const d = this.drawables.get(op.clipId);
      const clip = clipById.get(op.clipId)!;
      const geo = this.srcDims.get(op.clipId)
        ?? (d ? { w: d.w, h: d.h } : null);
      return op.kind === "clip" && d && geo
        ? finalizeOp(op, detail, clip, this.canvas, geo.w, geo.h, n)
        : op;
    });
    this.ops = finalOps;
    drawPlan(ctx, finalOps,
      (op) => this.liveDrawable(this.drawables.get(op.clipId))
      /* P6-R/R3 — a prewarmed but not-yet-bound element still paints
       * its parked frame: falling back to the pooled source's
       * current() covers the boundary-adoption window (runs 27/30
       * painted black while the bind was in flight). */
      ?? this.liveDrawable(
        this.pool.peek(op.clipId)?.current() ?? null),
      this.canvas);
    this.hooks.onPresented?.(n);
    return n;
  }

  /** Fast path during transport: repaint whatever frame each video
   * element currently presents (no seeking). */
  repaintPresented(n: number): number | null {
    const ctx = this.ctx, detail = this.detail, ad = this.admission;
    if (!ctx || !detail || !ad || !ad.rateOk || this.disposed) {
      return null;
    }
    if (detail.revision !== this.boundRevision) {
      this.markStale(); return null;
    }
    // P-4/P-5 — decided-rendered frame: repaint the segment
    // element's presented frame (no seeking during playback).
    const seg = this.segmentFor(n);
    if (seg) {
      const src = this.segSources.peek(seg.id);
      const fresh = src instanceof SegmentFrameSource ? src.current() : null;
      const d = fresh ?? this.segDrawable;
      this.ops = [];
      /* Hold the last painted composite across a decode gap: a
       * covering element still fetching metadata — or a stale
       * drawable whose element was recycled — must not flash black
       * over live playback. */
      const dead = d?.draw instanceof HTMLVideoElement
        && d.draw.readyState < HTMLMediaElement.HAVE_CURRENT_DATA;
      if (!d || dead) return null;
      this.segDrawable = d;
      this.drawSegment(d);
      /* R1-B — verified presentation while playing: an element that
       * presents to the compositor but never delivers a readable
       * bitmap is presentation-broken — after a bounded miss window,
       * exclude its row so the alternate verified cover (or the
       * honest fallback) serves instead. Bounded: each row excludes
       * once and stays excluded for the session. */
      if (fresh && src instanceof SegmentFrameSource) {
        const el = src.element();
        if (el && !el.paused) {
          if (this.segPaintMissId !== seg.id) {
            this.segPaintMiss = 0;
            this.segPaintMissId = seg.id;
          }
          const p = src.paintProbe();
          if (p === "painted") {
            this.segPaintMiss = 0;
          } else if (p === "blank"
              && ++this.segPaintMiss
                  >= PreviewCoordinator.SEG_PAINT_MISS_LIMIT) {
            this.diagnostics.push(
              `segment ${seg.id.slice(-6)} presents but never paints`
              + " — excluding this element");
            this.hooks.onDiagnostics?.(this.diagnostics);
            this.segExcluded.add(seg.id);
            this.segSources.remove(seg.id);
            this.segDrawable = null;
            this.segPaintMiss = 0;
            return null;
          }
        }
      }
      /* P6-NQ — segment starvation escalation under assist: the same
       * drift signature as clip ops — a playing segment element that
       * presents 'painted' while its decode position sits far off the
       * clocked frame escalates to verified native segment delivery
       * (sticky); the starved element is released. */
      if (this.nativeMode === "assist"
          && src instanceof SegmentFrameSource) {
        const el = src.element();
        const posS = (n - seg.start_frame)
          * seg.fps_den / seg.fps_num;
        const driftS = el ? Math.abs(el.currentTime - posS) : 0;
        const key = `seg:${seg.id}`;
        const starved = el != null && !el.seeking
          && driftS > PreviewCoordinator.NATIVE_DRIFT_S;
        if (starved) {
          const t = (this.nativeDriftTicks.get(key) ?? 0) + 1;
          this.nativeDriftTicks.set(key, t);
          if (t >= PreviewCoordinator.NATIVE_DRIFT_TICKS) {
            try {
              const nat = this.makeSegSource(seg.id, true);
              this.diagnostics.push(
                `segment ${seg.id.slice(-6)} starved `
                + `${driftS.toFixed(2)}s off the clock — escalating `
                + "to verified native delivery");
              this.hooks.onDiagnostics?.(this.diagnostics);
              this.segSources.remove(seg.id);
              this.segSources.put(seg.id, nat);
              this.segDrawable = null;
              if (el) try { el.pause(); } catch { /* best effort */ }
            } catch { /* row gone — next tick re-decides */ }
            this.nativeDriftTicks.delete(key);
            return null;
          }
        } else {
          this.nativeDriftTicks.delete(key);
        }
      }
      /* A held paint across a decode gap is not a fresh presentation
       * of n — report the element's actual presented index, never the
       * requested one, and claim nothing when the paint was held. */
      if (!fresh) return null;
      const el = (src as SegmentFrameSource).element();
      const presented = el
        ? seg.start_frame
          + Math.floor(el.currentTime * seg.fps_num / seg.fps_den)
        : n;
      this.hooks.onPresented?.(presented);
      return presented;
    }
    this.segDrawable = null;
    // P-5 — the fidelity badge tracks the decided source during
    // playback too: an unavailable interval must not keep showing a
    // prior 'interactive — approximate' claim.
    const repaintDecision = this.decisionFor(n);
    if (repaintDecision.source === "unavailable"
        || repaintDecision.source === "rendered") {
      /* Same honesty rule as requestFrame — a rendered-required span
       * whose covers were all excluded declares the requirement
       * unavailable; the composite still paints decodable content. */
      this.setFidelity("unavailable — requires rendered preview");
    } else {
      this.setFidelity(ad.hasVisual
        ? (this.verifiedMode ? "interactive — approximate"
          : "interactive — approximate (unverified frame mapping)")
        : "schematic");
    }
    const prof = this.compositeDecode(repaintDecision);
    const ops = this.applySelection(compositePlan(detail, ad, n),
      prof);
    const clipById = new Map(detail.clips.map((c) => [c.id, c]));
    const finalOps = ops.map((op) => {
      const d = this.drawables.get(op.clipId);
      const clip = clipById.get(op.clipId)!;
      const geo = this.srcDims.get(op.clipId)
        ?? (d ? { w: d.w, h: d.h } : null);
      return op.kind === "clip" && d && geo
        ? finalizeOp(op, detail, clip, this.canvas, geo.w, geo.h, n)
        : op;
    });
    this.ops = finalOps;
    const r = drawPlan(ctx, finalOps,
      (op) => this.liveDrawable(this.drawables.get(op.clipId))
      /* P6-R/R3 — a prewarmed but not-yet-bound element still paints
       * its parked frame: falling back to the pooled source's
       * current() covers the boundary-adoption window (runs 27/30
       * painted black while the bind was in flight). */
      ?? this.liveDrawable(
        this.pool.peek(op.clipId)?.current() ?? null),
      this.canvas);
    /* P6-NQ — mid-playback starvation escalation under assist: a
     * playing element that paints 'painted' while its decode position
     * sits far off the frame the clock requires is presenting stale
     * content — the luma probe cannot see it, and no seek-path probe
     * runs during playback. Sustained drift escalates the clip to the
     * verified native path (sticky) and pauses the starved element so
     * its decoder stops competing for the pipeline. */
    if (this.nativeMode === "assist") {
      const driftSeen = new Set<string>();
      for (const op of finalOps) {
        if (op.kind !== "clip") continue;
        driftSeen.add(op.clipId);
        if (this.pool.peek(op.clipId) instanceof NativeFrameSource
            || this.admission?.byClip[op.clipId]?.mode === "image") {
          this.nativeDriftTicks.delete(op.clipId);
          continue;
        }
        /* pool.peek, not source() — rep-gating must not hide a
         * starved wrong-tier element from the drift check. */
        const s = this.pool.peek(op.clipId);
        const el = s instanceof VideoFrameSource ? s.element() : null;
        const clip = clipById.get(op.clipId);
        const map = clip ? sourceMapping(clip, detail, n) : null;
        const driftS = el && map
          ? Math.abs(el.currentTime - map.seekS) : 0;
        const starved = el != null && map != null && !el.seeking
          && driftS > PreviewCoordinator.NATIVE_DRIFT_S;
        if (starved) {
          const t = (this.nativeDriftTicks.get(op.clipId) ?? 0) + 1;
          this.nativeDriftTicks.set(op.clipId, t);
          if (t >= PreviewCoordinator.NATIVE_DRIFT_TICKS) {
            const nat = this.makeNative(op.clipId,
              this.proxyFor(clip!.source_asset_id)?.id ?? null);
            if (nat) {
              this.diagnostics.push(
                `clip ${op.clipId.slice(-6)} starved ${driftS.toFixed(2)}s`
                + " off the clock — escalating to verified native delivery");
              this.hooks.onDiagnostics?.(this.diagnostics);
              this.pool.remove(op.clipId);
              this.pool.put(op.clipId, nat);
              try { el.pause(); } catch { /* best effort */ }
            }
            this.nativeDriftTicks.delete(op.clipId);
          }
        } else {
          this.nativeDriftTicks.delete(op.clipId);
        }
      }
      for (const k of [...this.nativeDriftTicks.keys()]) {
        if (!driftSeen.has(k)) this.nativeDriftTicks.delete(k);
      }
    }
    /* P6-N N3 — native playback delivery: each clock-advanced frame
     * is fetched through the verified path, bounded to ONE in-flight
     * delivery — a tick that lands while a decode is still running
     * holds the last verified frame (the audio clock never waits;
     * a held frame is an honest hold, never a substitution). */
    if (this.nativeMode !== "off"
        && ops.some((o) => o.kind === "clip"
          && this.pool.peek(o.clipId) instanceof NativeFrameSource)) {
      if (this.nativePlayPending) {
        nativeStats.heldTicks++;   // clock advanced past an in-flight
      } else {                     // decode — an honest held frame
        this.nativePlayPending = true;
        /* Clock-lead: the delivery pipeline (session read + bitmap
         * bind + paint) costs about one frame — request the frame the
         * clock will HAVE at present so the painted identity lands
         * inside the ±1 window instead of trailing it. */
        const lead = n + 1 < this.programEndFrames ? n + 1 : n;
        void this.requestFrame(lead, true)
          .finally(() => { this.nativePlayPending = false; });
      }
    }
    this.hooks.onPresented?.(n);
    return r.pending.length ? null : n;
  }

  /** P-6-E2 — bounded decode prewarm: while the transport plays,
   * materialize + position the sources the playhead needs inside
   * `horizonF` — the next covering segment row (a rendered span's
   * whole-canvas cold decode is the worst held state) and clip ops
   * at the horizon edge whose source isn't pooled yet. Bounded:
   * never exceeds the pool caps (evicting a live/parked decoder for
   * speculation is a worse trade — a full pool simply skips), and
   * look-ahead decisions run through the PURE select rule so the
   * documented latch state is never advanced early. The real
   * requestFrame at entry still verifies identity — warm only pays
   * the metadata + position cost ahead of the deadline. */
  prewarmAhead(n: number, horizonF: number): void {
    const detail = this.detail, ad = this.admission;
    if (!detail || !ad || !ad.rateOk || this.disposed) return;
    /* Next segment row covering within the horizon — 'rendered'
     * decision decided purely (no latch mutation). */
    const decidePure = (m: number): SourceDecision => {
      if (this.coverage) {
        const iv = intervalAt(this.coverage.intervals, m);
        return iv ? selectSource(this.hybridMode, iv)
          : { source: "unavailable",
            reason: `frame ${m} is outside the visual program` };
      }
      if (this.renderedMode) {
        const s = coveringSegment(this.liveSegments(), m,
          this.segmentProfile);
        if (s) return { source: "rendered", reason: "rendered mode" };
      }
      return { source: "original", reason: "interactive composite" };
    };
    for (const row of this.liveSegments()) {
      if (row.start_frame <= n || row.start_frame > n + horizonF
          || decidePure(row.start_frame).source !== "rendered") {
        continue;
      }
      if (this.segSources.peek(row.id)) {
        this.segSources.get(row.id).warm();
        continue;
      }
      if (this.segSources.size >= this.segSources.cap) {
        /* Evict a strictly-past row — finished segments are dead
         * weight for forward play (a backward seek re-acquires
         * honestly). Never evict a live or future decoder for
         * speculation. */
        const past = this.segments.find((r) =>
          r.end_frame <= n && this.segSources.peek(r.id));
        if (!past) break;
        this.segSources.remove(past.id);
      }
      this.segSources.get(row.id).warm();
    }
    /* Clip ops at the horizon edge: build the future-tier source
     * ahead of the boundary — a cold boundary composite otherwise
     * holds black for the element's whole metadata+seek latency. */
    if (decidePure(n + horizonF).source === "rendered"
        || decidePure(n + horizonF).source === "unavailable") {
      return; // the segment (or an honest unavailable) covers it
    }
    const want: "original" | "proxy" = this.sourceProfile ? "proxy"
      : (decidePure(n + horizonF).source === "proxy"
        ? "proxy" : "original");
    const prof = this.sourceProfile
      ?? (want === "proxy" ? this.effProfile() : null);
    for (const op of compositePlan(detail, ad, n + horizonF)) {
      if (op.kind !== "clip") continue;
      if (this.pool.peek(op.clipId)) continue;
      if (this.pool.size >= this.pool.cap) break;
      const c = detail.clips.find((x) => x.id === op.clipId);
      if (!c) continue;
      if (ad.byClip[op.clipId]?.mode === "image") {
        const s = new ImageFrameSource(
          this.projectId, c.source_asset_id);
        this.pool.put(op.clipId, s); s.warm(); continue;
      }
      const px = prof ? this.proxies.find((p) =>
        p.asset_id === c.source_asset_id && p.profile === prof
        && p.status === "ready" && p.file_url) : null;
      const s = new VideoFrameSource(this.projectId,
        c.source_asset_id, c.src_fps_num, c.src_fps_den,
        px?.id ?? null);
      this.pool.put(op.clipId, s);
      /* Warm at the position the boundary will actually need: a
       * future clip's ENTRY frame (seeking to the horizon's mapped
       * frame would force a second cold seek back to the start);
       * a live-but-unpooled clip warms at its horizon position. */
      const entry = c.start_frames > n
        ? sourceMapping(c, detail, c.start_frames)?.seekS
        : null;
      s.warm(entry ?? op.seekS);
    }
  }

  /** P-4 — paint a whole-canvas segment drawable: black base, then
   * the frame aspect-fitted (the segment's dims are the profile-
   * bounded preview geometry of the same canvas aspect — fit is
   * scale-only, never a re-layout). */
  private drawSegment(d: Drawable | null): void {
    const ctx = this.ctx;
    if (!ctx) return;
    ctx.save();
    ctx.globalAlpha = 1; ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, this.canvas.w, this.canvas.h);
    if (d?.draw
        && !(d.draw instanceof HTMLVideoElement && !d.draw.isConnected)) {
      try {
        const [fw, fh] = fitDims(d.w, d.h, this.canvas.w, this.canvas.h);
        ctx.drawImage(d.draw, 0, 0, d.w, d.h,
          (this.canvas.w - fw) / 2, (this.canvas.h - fh) / 2, fw, fh);
      } catch {
        /* element invalidated mid-repaint (pool recycle, blob revoke)
         * — drop it so the next tick re-reads current() rather than
         * wedging the repaint loop on a dead drawable. */
        this.segDrawable = null;
      }
    }
    ctx.restore();
  }

  /** Segment element for transport playback/drift correction. */
  segmentEl(n: number): HTMLVideoElement | null {
    const seg = this.segmentFor(n);
    if (!seg) return null;
    const src = this.segSources.peek(seg.id);
    return src instanceof SegmentFrameSource ? src.element() : null;
  }

  /** The segment row currently serving playback, if any. */
  segmentRowFor(n: number): PreviewSegment | null {
    return this.segmentFor(n);
  }

  /** Source handle for transport playback/drift correction —
   * rep-gated: a parked wrong-tier element must never be steered or
   * presented. */
  source(clipId: string): FrameSource | undefined {
    const s = this.pool.peek(clipId);
    if (s instanceof VideoFrameSource
        && s.rep !== this.compositeSource) return undefined;
    if (s instanceof NativeFrameSource
        && s.repKind !== this.compositeSource) return undefined;
    return s;
  }

  /** Present the video element of a clip for playback (no seek). */
  videoEl(clipId: string) {
    const s = this.source(clipId);
    return s instanceof VideoFrameSource ? s.element() : null;
  }

  /** Whether a decoded drawable is cached for a clip — static sources
   * paint from it without ever playing. */
  hasDrawable(clipId: string): boolean {
    const d = this.drawables.get(clipId);
    return !!d && !!d.draw;
  }

  /** Register a live drawable for a clip (transport-driven). */
  notePresented(clipId: string): void {
    const s = this.source(clipId);
    const d = s?.current() ?? null;
    if (d) this.drawables.set(clipId, d);
  }

  dispose(): void {
    this.disposed = true;
    this.gen++;
    this.attachGen++;
    this.pool.disposeAll();
    this.drawables.clear();
    this.srcDims.clear();
    this.srcSha.clear();
    this.proxies = [];
    this.segments = [];
    this.segSources.disposeAll();
    this.segDrawable = null;
    this.segExcluded.clear();
    this.segPaintMiss = 0;
    this.segPaintMissId = null;
    this.nativeDriftTicks.clear();
    this.issuedPrefetch.clear();
    this.issuedJobs.clear();
    this.renderedMode = false;
    this.ctx = null; this.detail = null; this.ops = [];
    this.setState("idle");
  }
}
