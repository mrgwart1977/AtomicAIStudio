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
  compositePlan, drawPlan, finalizeMatte, finalizeOp,
  previewCanvas,
  type CanvasSize, type Ctx2d, type DrawOp, type DrawOpts,
  type PixelCtx,
} from "./compositor";
import {
  ImageFrameSource, SegmentFrameSource, SourcePool,
  VideoFrameSource, rvfcSupported,
  type Drawable, type FrameResult, type FrameSource,
} from "./frameSource";
import { fitDims, programEnd } from "./frameMap";
import { coveringSegment } from "./previewSegments";
import {
  SourceLatch, type SourceDecision,
} from "./hybridSelect";
import {
  fetchCoverage, generatingFrames, planPrefetch,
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
  private segSources = new SourcePool<SegmentFrameSource>(
    4, (id) => this.makeSegSource(id));
  /** Presented drawable of the segment currently painting, if any. */
  private segDrawable: Drawable | null = null;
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
  /** AVEP-4-I5 — inspection-mode selection the Compositing workspace
   * pins (undefined = the normal composite). Presentation state only;
   * never mutates draw order or committed data. */
  private inspect: DrawOpts["inspect"] | undefined;
  /** AVEP-4-I5 — inspection-only solo set (empty/undefined = all
   * layers draw). */
  private solo: ReadonlySet<string> | undefined;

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
    return new VideoFrameSource(this.projectId, c.source_asset_id,
      c.src_fps_num, c.src_fps_den, px?.id ?? null);
  }

  private makeSegSource(rowId: string): SegmentFrameSource {
    const row = this.segments.find((r) => r.id === rowId);
    if (!row) throw new Error(`segment row ${rowId} is no longer listed`);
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
  private decisionFor(n: number): SourceDecision {
    if (this.coverage) {
      return this.latch.resolve(
        this.coverage.intervals, n, this.hybridMode);
    }
    if (this.renderedMode) {
      const seg = coveringSegment(this.segments, n, this.segmentProfile);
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
  segmentFor(n: number): PreviewSegment | null {
    if (this.decisionFor(n).source !== "rendered") return null;
    return coveringSegment(this.segments, n,
      this.coverage ? this.effProfile() : this.segmentProfile);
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
  maybePrefetch(playhead: number,
                requestSegment: (start: number, end: number)
                  => Promise<unknown>): void {
    if (!this.coverage) return;
    const lim = this.coverage.limits;
    const reqs = planPrefetch(this.hybridMode,
      this.coverage.intervals, playhead, {
        lookahead: lim.prefetch_lookahead_frames,
        maxAuto: lim.max_auto_requests,
        maxSegmentFrames: lim.max_segment_frames,
      }, generatingFrames(this.segments, this.effProfile()));
    for (const r of reqs) {
      const key = `${r.start_frame}-${r.end_frame}`;
      if (this.issuedPrefetch.has(key)
          || [...this.issuedPrefetch].some((k) => {
            const [s, e] = k.split("-").map(Number);
            return s < r.end_frame && e > r.start_frame;
          })) continue;
      this.issuedPrefetch.add(key);
      requestSegment(r.start_frame, r.end_frame)
        .catch(() => { /* governed refusal — visible in job state */ });
    }
  }

  /** Prune issued-prefetch keys once a real row covers the request —
   * from then on the row's own status governs the plan. */
  private pruneIssued(rows: PreviewSegment[]): void {
    for (const key of this.issuedPrefetch) {
      const [s, e] = key.split("-").map(Number);
      if (rows.some((r) => r.profile === this.effProfile()
          && r.start_frame <= s && r.end_frame >= e))
        this.issuedPrefetch.delete(key);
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
   * per-frame decision changes (never per-op); a flip disposes
   * pooled elements so newly-created sources bind the new tier. */
  private compositeSource: "original" | "proxy" | null = null;
  /** The proxy profile decode-tier sources bind (explicit select or
   * the unified quality under a 'proxy' decision); null = original. */
  private decodeProf: string | null = null;

  /** Resolve the composite decode tier for this frame's decision and
   * recycle pooled sources on a flip. Explicit sourceProfile stays
   * the sticky override (refused semantics preserved). */
  private compositeDecode(decision: SourceDecision): string | null {
    const want: "original" | "proxy" = this.sourceProfile
      ? "proxy"
      : (decision.source === "proxy" ? "proxy" : "original");
    if (this.compositeSource !== want) {
      this.compositeSource = want;
      this.pool.disposeAll();
      this.drawables.clear();
    }
    this.decodeProf = this.sourceProfile
      ?? (want === "proxy" ? this.effProfile() : null);
    return this.decodeProf;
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
      this.coverage = cov;
      const assets: Record<string, Asset> = {};
      this.assetsMeta = {};
      for (const a of page.items) {
        assets[a.id] = a;
        this.assetsMeta[a.id] = { name: a.name, kind: a.kind };
      }
      this.srcDims.clear();
      for (const c of detail.clips) {
        const p = (assets[c.source_asset_id]?.media_json?.probe
          ?? {}) as { width?: number; height?: number };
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

  /** AVEP-4-I5 — pin an inspection view (original/alpha/matte on one
   * clip) or return to the normal composite. Presentation only — the
   * caller re-requests the current frame. */
  setInspect(inspect: DrawOpts["inspect"] | undefined): void {
    this.inspect = inspect ?? undefined;
  }

  /** AVEP-4-I5 — pin an inspection-only solo set (or clear it).
   * Presentation only; the caller re-requests the current frame. */
  setSolo(solo: ReadonlySet<string> | undefined): void {
    this.solo = solo ?? undefined;
  }

  /** AVEP-4-I5 — offscreen surface factory for matte evaluation.
   * A real canvas 2d context in production; null where DOM canvas
   * is unavailable (jsdom tests) — the matte path then reports the
   * op pending honestly, never a silently un-matted draw. */
  private makeScratch = (w: number, h: number): PixelCtx | null => {
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    return c.getContext("2d") as unknown as PixelCtx | null;
  };

  private drawOpts = (): DrawOpts => ({
    scratch: this.makeScratch,
    drawableForClip: (clipId) => this.drawables.get(clipId) ?? null,
    inspect: this.inspect,
    solo: this.solo,
  });

  /** Render output frame n into the bound canvas. Latest-request-wins:
   * an older generation never paints after a newer request. Returns
   * the painted frame or null when superseded/failed. */
  async requestFrame(n: number): Promise<number | null> {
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
    const seg = decision.source === "rendered"
      ? coveringSegment(this.segments, n,
          this.coverage ? this.effProfile() : this.segmentProfile)
      : null;
    if (seg) {
      let res: FrameResult;
      try {
        res = await this.segSources.get(seg.id).frameAt(
          n, g, this.isCurrent);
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
    if (decision.source === "unavailable") {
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
      const src = this.pool.get(op.clipId);
      let res: FrameResult;
      try {
        res = await src.frameAt(
          op.frameIdx, op.winLo, op.winHi, g, this.isCurrent);
      } catch (e) {
        // e.g. a selected proxy's blob vanished server-side after the
        // row was listed — honest decode failure, never silent.
        res = { ok: false, verified: false,
          reason: (e as Error).message };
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
      /* AVEP-4-I5 — the matte SOURCE's frame at n: the matte samples
       * the source's evaluated canvas-space stream, so its decode is
       * part of the op's own frame work. Hidden-lane sources are
       * ordinary clips in the pool — the same bounded decode. */
      const m = op.matte;
      if (m?.present) {
        const msrc = this.pool.get(m.sourceClipId);
        let mres: FrameResult;
        try {
          mres = await msrc.frameAt(
            m.frameIdx, m.winLo, m.winHi, g, this.isCurrent);
        } catch (e) {
          mres = { ok: false, verified: false,
            reason: (e as Error).message };
        }
        if (!this.isCurrent(g)) return null;
        if (!mres.ok) {
          this.diagnostics.push(
            `frame ${m.frameIdx} of matte source ` +
            `${m.sourceClipId}: ${mres.reason}`);
          this.setState("failed");
          this.hooks.onDiagnostics?.(this.diagnostics);
          return null;
        }
        this.drawables.set(m.sourceClipId, mres.drawable ?? null);
      }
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
      let o = op.kind === "clip" && d && geo
        ? finalizeOp(op, detail, clip, this.canvas, geo.w, geo.h, n)
        : op;
      /* AVEP-4-I5 — the matte source's canvas-space geometry uses ITS
       * canonical dims + transform (never the layer's). */
      const m = o.matte;
      if (m?.present) {
        const ms = clipById.get(m.sourceClipId);
        const md = this.drawables.get(m.sourceClipId);
        const mgeo = this.srcDims.get(m.sourceClipId)
          ?? (md ? { w: md.w, h: md.h } : null);
        if (ms && mgeo) {
          o = finalizeMatte(o, detail, ms, this.canvas,
            mgeo.w, mgeo.h, n);
        }
      }
      return o;
    });
    this.ops = finalOps;
    drawPlan(ctx, finalOps,
      (op) => this.drawables.get(op.clipId) ?? null, this.canvas,
      this.drawOpts());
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
    if (repaintDecision.source === "unavailable") {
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
    /* AVEP-4-I5 — repaint never re-seeks: a matte source's cached
     * drawable is the last requestFrame's frame (temporally stale for
     * n), so a live matte evaluation can't be claimed here. Drawing
     * without the matte would present a silently wrong composite —
     * the op reports pending instead (transport shows the held paint
     * + pending state; a qualified matte repaint needs a decoded
     * requestFrame or rendered segment). */
    const r = drawPlan(ctx, finalOps,
      (op) => this.drawables.get(op.clipId) ?? null, this.canvas,
      { scratch: this.makeScratch,
        /* no drawableForClip — matte sources never resolve from a
         * stale cached frame here */
        inspect: this.inspect, solo: this.solo });
    this.hooks.onPresented?.(n);
    return r.pending.length ? null : n;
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
    if (d?.draw) {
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

  /** Source handle for transport playback/drift correction. */
  source(clipId: string): FrameSource | undefined {
    return this.pool.peek(clipId);
  }

  /** Present the video element of a clip for playback (no seek). */
  videoEl(clipId: string) {
    const s = this.source(clipId);
    return s instanceof VideoFrameSource ? s.element() : null;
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
    this.proxies = [];
    this.segments = [];
    this.segSources.disposeAll();
    this.segDrawable = null;
    this.renderedMode = false;
    this.ctx = null; this.detail = null; this.ops = [];
    this.setState("idle");
  }
}
