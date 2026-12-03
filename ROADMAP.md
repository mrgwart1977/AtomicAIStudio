# Roadmap

Honest status. "Done" = implemented, tested, merged. "In progress" =
active PR(s). "Planned" = designed or scoped, not implemented.

## Completed

| Milestone | Content |
|---|---|
| M0 / M0.1 | Tauri 2 + FastAPI sidecar foundation, hardware detection, compatibility adapters, SQLite migrations, project isolation, PyInstaller backend, NSIS installer |
| M1 / M1.1 | Projects/dashboard, versioned bibles, CAS asset store, `.atomicpkg` backup/restore, durable jobs, workspace UI |
| M2 | Scenes/shots/casting, visual storyboard, command/audit/undo |
| M3 | Local image generation — SD 1.5 fp16 GGUF via stable-diffusion.cpp (Vulkan/CUDA), approved model downloads w/ integrity checks, provenance, cancellation |
| M4.0 | Local video — Wan 2.1 T2V 1.3B fp16, approved component downloads, supervised workers, admission control, recovery |
| M4.0.1 | Production FFmpeg media engine (pinned BtbN LGPL shared build) |
| M4.1 (Phase 1–2B) | Persistent sd-server worker path (contract, `-m` preload, first-run watchdog incl. PID-identity kills, enforced gates) — code complete; first real image run pending host RAM (see docs/first-run-watchdog.md) |
| C1 | Provider Manager foundation — 60-entry catalog, DPAPI credential vault, settings UI, mock connectivity tests |
| C1.5 foundation | Strategy evidence records (strategy_id, ToS evidence + checked dates, auth/cost/reliability), `validate_catalog()`, staleness demotion → `needs_recheck` + enable-block, `cloud-assisted`/`cloud-external` adapter kinds, `external_source` import provenance (`user_reported`) |
| C1.5 slice 2 | Bridge dispatch (`bridge.prepare`/`launch`/`import` commands — user-driven only, no programmatic calls, no browser automation) + `GET /api/providers/{key}/capabilities` per-feature report (`catalog_documented` honesty label; T1 always `t1_not_implemented`) |
| C1.5 slice 3 | Bridge UI + desktop integration: Tauri Opener launch consumer (host-scoped `opener:allow-open-url`, 47 catalog hosts, sync-tested), Settings → Providers capability report + canonical T2 assisted workflow (prepare→copy→confirm→open→import), gesture-only clipboard — see docs/plans/C1_5_ACCESS_BRIDGE.md |
| C1.5 slice 4 | ImportWatcher: `import_dir` designation (path-minimized audit), `bridge.watch.scan` (bounded non-recursive stat-only), `from_watch` import revalidation, Stage B opt-in polling — `ImportWatchService` single task + daemon worker, `bridge.watch.enable`/`.disable` audited opt-in, gen/fingerprint stale-result guard, degraded/paused states, `GET /api/providers/{k}/watch` |
| Tooling | `scripts/validate.ps1` local validation, optimized CI (path-gating, caching, timeouts, concurrency) |
| A1 (Phase A) | Integrated screenplay + deterministic shot-list scaffold — ordered scenes/elements with speaker/location refs, beat→shot sync (manual-edit preservation, approval-gated destructive apply), stale-safe linear undo/redo — merged `7464d61` |
| A2 (Phase A) | Shot planning + storyboard board — `planning_json` (all 10 spec follow modes, framing/placement/lighting, rational fps, continuity refs), shot-scoped CAS media links with missing-media flags, drag/drop + keyboard reorder, duplicate, bulk-select archive, screenplay-sync preservation — merged `30a16a8` |
| A3 (Phase A) | Shot keyframes + mock image generation — durable `keyframe.generate` jobs (hold-barrier deterministic cancel), continuity-aware compose drafts with user-prompt ownership, stale-result pins (`expected_keyframe`/`expected_prompt`/`expected_result_revision`/`expected_planning_sha`), CAS result landing via audited `keyframe.result`, pin/archive/undo, mock provenance — merged `8fc1910` |
| A4 (Phase A) | Motion clips — shot-bound keyframe→video beats via `mock.video` (real H.264 encode + real ffprobe metadata, deterministic hold barrier, source-keyframe + planning + revision stale pins), timeline clip placement with rational fps conversion, export integration, backup v5, installed acceptance 15/15 — merged `9a7c0723` |
| A5 (Phase A) | Dialogue segments + mock audio — speaker-bound lines (screenplay scene/element + storyboard scene/shot refs, SET NULL unlink keeps text), character voice-profile resolution with missing-voice flags, deterministic `mock.audio` WAV (real PCM `pcm_s16le`, ffprobe + decode-check, hold-barrier cancel, no temp leaks), stale pins on segment authored fields + speaker/voice + element/parenthetical + scene/shot state (`result_stale` flag, screenplay unlink warnings), audio-lane placement via existing timeline geometry + PCM parity, backup v6, installed acceptance 17/17 — merged `ad1013a` |
| U-5d-0b β3-B3.2 | Verified **synthetic** runtime acquisition foundation (`racq:v0`) — latest merged stage of the U-5d-0b track (α physical GPU identity `PR #194` → β1+2 runtime qualification + synthetic device-binding `PR #195` → β3-B2 isolated trusted runtime reference `rref:v0` `PR #196` → β3-B3.2 acquisition `PR #197`, merge `5b0998d`): canonical acquisition identity, bounded synthetic authority + revocation precedence, entire-inventory asset uniqueness, bounded transport + archive SHA-256, verified file-backed association (raw-fd rehash, same-handle preflight/extraction, final check), complete metadata preflight before member writes, junction/reparse refusal, explicit data-descriptor (bit-3) refusal, deterministic ExitStack resource ownership, cancellation + controlled refusal, isolated staging evidence — **non-production** (no importers; all envelopes declare `execution_eligible:false`) — see docs/u5d0b-b3b3-2-closeout.md |
| RR-01 | Protected backend regression reliability — test-only, three protected tests corrected deterministically inside a bounded three-file boundary (B1 lock-serialized background RAM-callback isolation for the armed request-path psutil raiser; B2 claim-seam deterministic queued-job cancellation; B3 caller-attributed event-driven monitor-tick observation replacing a fixed sleep window) — zero production changes, one new permanent protected regression case (`test_ep_raiser_isolates_background_pressure_check`), merged `9ed759e` (`PR #200`), merged-main CI all six jobs green — a reliability intervention, not an installation milestone — see docs/rr01-protected-regression-reliability-closeout.md |
| U-5d-0b β3-B3.3 | Versioned Synthetic Installation and Failure-Safe Publication (`rgen:v0`) — full SHA-256 generation identity + canonical descriptor, filesystem-only synthetic installation in an isolated `runtime-gens` namespace (no active-generation selection pointer), independent acquisition identity recomputation + expected managed-member inventory, same-volume Windows-first create-only publication with generation-specific publication records, explicit physical (namespace rename) + logical (create-only record link) commit semantics, failure-safe uncertain-publication handling, N1/N2/N3 hardening (writing-handle identity binding, operation-bound commit evidence, atomic component locks + active-operation root leases, actual cross-process exclusion), R7-BR bounded publication-metadata association reads, observational reconciliation — **non-production** (all five non-activation declarations preserved) — 166 permanent regression cases, controlled integration of accepted RR-01/RR-02 main `1181a4c3`, merged `5854e02` (`PR #199`), merged-main CI all six jobs green — consolidated closeout + RR-02 formal documentation closure merged `072992a` (`PR #203`), merged-main CI `46308504741` all six jobs green — **formally closed; effective protected regression baseline 1669** — see docs/u5d0b-b3b3-3-closeout.md (also the consolidated RR-02 formal documentation closure record) |

| U-5d-0b G1/G3/RR-04 | Executable protected-baseline governance — ratified `protected-manifest/v1` (1770 nodes / 19 files, `f0ec242a…`), ratified `disposition-policy/v2` (3 approved conditional local exceptions, `1f2bc55c…`), `governance-evidence/v2` public-safe canonical evidence + create-only reporter, standalone verifier + CI enforcement on both backend legs with dedicated independently-propagating manifest/policy steps, immutable tested-identity binding, ratified digest anchors — G3-1C technically complete through F2/F4/F5/F6 corrections and H7a/H7b micro-hardening (PRs #208 `df7e454f` / #210 `e8a7e802`, merged-main CI `46655421454` all six jobs green); RR-04 technically complete (PR #209); consolidated formal closure **effective** — documentation merged `1ae1f7e` (PR #211), merged-main CI `46718183316` all six jobs green — see docs/u5d0b-g1-g3-rr04-consolidated-closeout.md |

## U-5d-0b program sequence (canonical)

Owner-maintained stage sequence for the U-5d-0b runtime track. Each stage proceeds only under separate explicit owner authorization; architecture assessment acceptance is distinct from implementation completion. The β3-B3 program is not complete.

| Stage | Disposition |
|---|---|
| β3-B3.1 | Architecture assessment — accepted |
| β3-B3.2 | Verified acquisition and safe extraction (`racq:v0`) — formally closed (PR #197) — see docs/u5d0b-b3b3-2-closeout.md |
| β3-B3.3 | Versioned synthetic installation and failure-safe publication (`rgen:v0`) — formally closed (PRs #199, #203) — effective protected regression baseline 1669 — see docs/u5d0b-b3b3-3-closeout.md |
| β3-B3.4 | Controlled acquisition-to-installation integration — **formally closed** — merged `0c63d1d` (PR #205); consolidated closeout + RR-03 formal documentation closure merged `a7e1754` (PR #207), merged-main CI `46456561985` all six jobs green — effective protected baseline promoted to **1770** — see docs/u5d0b-b3b3-4-consolidated-closeout.md |
| β3-B4 | Explicit reference enrollment (`renroll:v0`) — **technically complete** (B4-I PR #212 `8e7fbde5`, B4-II PR #213 `59007da9`, B4-III PR #214 `02432a3`, RR-06-B PR #215 `81643f9`); consolidated formal closure documentation prepared — effective only after separate authorized merge and successful merged-main verification — see docs/u5d0b-b4-rr06-consolidated-closeout.md |
| β3-C | Qualification harness — held |
| β3-D | Actual qualification — held |
| β3-E | Review and closure — held |

Reliability interventions RR-01, RR-02, RR-03 and RR-04 are formally closed (see docs/rr01-protected-regression-reliability-closeout.md, docs/u5d0b-b3b3-3-closeout.md, docs/u5d0b-b3b3-4-consolidated-closeout.md and docs/u5d0b-g1-g3-rr04-consolidated-closeout.md). RR-05 remains held. RR-06 (enrollment forced-termination synchronization reliability, PR #215, merge `81643f9`, implementation `b8bf180`, merged-main CI `47138868843`) is technically complete; its formal closure is consolidated in docs/u5d0b-b4-rr06-consolidated-closeout.md and becomes effective only after separate authorized documentation merge and successful merged-main verification.

Governance: ruleset `26991619` active and unchanged. GOV-01, G2 and G4 were previously formally closed. G1 (repository protection review) is dispositioned as a hybrid model — existing ruleset + procedural owner authorization — with G1-R1 (attributable identity + least privilege) remaining a deferred prerequisite, not implemented. G3 (executable protected-baseline enforcement) is implemented and verified: G3-0 targeted reconciliation → G3-1A/1B membership discovery (`8c3664ae`/`9e9c9d7`) → G3-1C enforcement (`1c28a88a`) with F2/F4/F5 corrections (`867813a`), F6 correction (`29e3df76`), PR #208 merged `df7e454f` → H7a/H7b enforcement micro-hardening (`2abd808b`), PR #210 merged `e8a7e802`, merged-main CI `46655421454` all six jobs green — **technically complete and enforcing** (G3-era baseline 1770 nodes / 19 files, digest `f0ec242a…`, policy `1f2bc55c…`, 83 governance tests, collection 4209 — subsequently evolved by β3-B4-III to 1997 nodes / 20 files, digest `80bedbab…`, policy `d3b7d962…`, 85 governance tests, collection 4438). G1/G3 + RR-04 consolidated formal closure is **effective** — documentation merged `1ae1f7e` (PR #211), merged-main CI `46718183316` all six jobs green. β3-B4 + RR-06 consolidated formal closure is prepared in docs/u5d0b-b4-rr06-consolidated-closeout.md — it becomes effective only on owner acceptance, an authorized exact-head documentation merge, and fresh merged-main verification; it is not effective while the documentation PR remains unmerged. Contributor guidance is maintained here and in `AGENTS.md`.

## In progress / next

| Item | Notes |
|---|---|
| M4.1 first real inference | code merged; blocked on host RAM ≥8 GiB target — single-job test awaits re-preflight + owner authorization |

## Planned (not implemented)

| Item | Notes |
|---|---|
| C1.5 slice 5a | §5 CLI detection Phase 1 (merged): catalog `cli{}` metadata for documented CLIs only (openai/claude/gemini), audited `bridge.cli.detect` — PATH + declared-dir lookup, no execution/subprocess/version probing, suffix + ancestor reparse validation, `verified: false` labeling, path-minimized audit |
| C1.5 remaining | §5 follow-ups — CLI operational integration (execution/version probing — **not yet authorized**), additional documented-CLI catalog entries, plugin surfaces; `verified_remote` provenance for T1 remote job ids (blocked on C2+ T1 dispatch) |
| C2–C7 | Provider connectivity phases: prompt preparation, site launchers (user-driven), MCP connector clients for T1 providers — all behind consent + mock-first testing |
| Audio workflows | generation + tracks |
| Editing timeline | assembly of generated clips |
| LTX integration | pending runtime maturity |
| A6 (Phase A) | First-cut assembly — deterministic `assembly.plan` proposals from ordered scenes/shots + motion clips + dialogue + shot-linked audio (V1/DX/MX lanes with deterministic overflow), per-item review + notes, non-destructive `assembly.apply` riding `timeline.insert_clip` with collapsed undo + pinned source fingerprints (stale apply refuses; result-asset liveness fingerprinted), manual-edit preservation with per-item `replace_keys` approval (broad replace refused), backup v7 (timeline EDL + plans/items), `AssemblyPanel` UI, installed acceptance 19/19 — merged `fa23db9` |
| A7 (Phase A) | Multi-GPU scheduling + cloud gates — per-device VRAM reservation accounting (`_reserved` map; unknown footprints claim devices exclusively, never pool VRAM), `requires` backend/vendor matching, lost-device reporting, balanced spread admission, FIFO-skip queueing (big waiters can't starve small jobs), atomic check-then-claim (RLock) + per-job queue reasons, `mock.gpu.sim` simulated worker exercising real claim/cancel/crash/restart paths, `cloud.plan` provider-neutral approval (capability + credential presence + cost + budget + availability) with `plan_fingerprint` pinned into cloud submits and `would_admit` re-verified at commit, queued-cancel spend-hold release, `ATOMIC_HW_JSON` simulated hardware hook (env-only, always flagged `simulated`, fail-safe to real probe), `reserved_vram_bytes` job column (migration `0026_a7`), `resolved_gpu`/`resolved_cloud` preview surfaces, ResourceSection reservation + simulated-device view, CloudPage/CloudImagePanel plan-gated approvals — 46 backend + 409 frontend tests, installed acceptance 17/17 — merged `5d8129c` |
| A8 (Phase A) | Filmmaking wizard — 15-stage guided flow (project → film settings → screenplay → scenes/dialogue → cast/continuity → shot scaffold → planning incl. all ten follow modes → keyframes → motion clips → dialogue/audio → first-cut plan → review/apply → edit → export config → export+verify) implemented as a thin orchestration layer over A1–A7 commands with zero parallel persistence; `GET /wizard` derives stage truth + generation-state honesty labels (planned/draft/simulated/generated/missing/failed/cancelled/stale/approved) from live rows; progress persists in `settings_json.wizard` via `project.update_settings` (legacy `first_film` blobs seed v2 with a notice); Beginner/Advanced are view modes over the same data; screenplay paste-import limited to the documented plain-text format — **merged** in PR #155 (`8fbdf96`, reviewed head `a3161f9`); 34/34 installed acceptance on `4e6fda3`; backup-import settings sanitizer hardened post-review (provider overrides stripped at the package boundary) |
| Multi-model image/video backends | per spec |

## Explicit non-goals for now

- Live cloud generation calls of any kind
- Paid AI API usage inside CI or tests
- Browser automation against provider sites
- Bundling or redistributing model weights

*Cloud-provider catalog entries describe capability tiers (T1 API /
T2 assisted / T3 manual / T4 external-only) — they are not claims of
working integrations.*
