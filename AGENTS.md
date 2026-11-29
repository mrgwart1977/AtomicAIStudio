# Agent notes — Atomic Dream Engine

## Commands
- Backend tests: `cd backend && .venv\Scripts\python -m pytest tests -q`
- Backend dev server: `scripts\dev-backend.ps1` (port 8788, token `dev`)
- UI build: `cd apps\desktop && npm run build` (tsc + vite)
- Full dev app: `cd apps\desktop && npm run tauri dev` (Rust at `%USERPROFILE%\.cargo\bin`)
- Installer: `scripts\build-sidecar.ps1` then `npm run tauri build` → NSIS in `src-tauri\target\release\bundle\nsis\`
- FFmpeg: approved regression build `n9.0.2` / `win64-lgpl-shared-9.0`, sha256-pinned in `backend/ffmpeg-manifest.json`, fetched by `scripts/fetch-ffmpeg.ps1`. On this machine also under `%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg_*\ffmpeg-*\bin\` (not on PATH).

## Conventions
- Spec of record: `docs/handoff/` (v0.9). Amendments extend, never silently remove.
- All project-owned rows carry `project_id` FK; isolation enforced in DB+API, not UI.
- Every mutation goes through the command system (preview → commit → audit).
- Jobs are durable rows in `generation_jobs`; idempotent via `idempotency_key`.
- Mock adapters are labeled `adapter_kind="mock"` — never present them as inference.
- Backend session token: `X-Atomic-Token` header only — `?token=` was removed in A3; the WS authenticates via a first-frame `{"type":"auth","token":...}` message.
- No model downloads, cloud calls, or paid work without explicit owner approval.
- C3-D2 img2img: `generate.image.img2img` → `cloud.image.img2img.sim`; the provider's `EndpointSpec.edit_path` is the implemented-contract gate — catalog `editing.img2img` alone never enables the mode.
- C3-D3 edit: `generate.image.edit` (`operation: inpaint|outpaint`) → `cloud.image.edit.sim`; gates on `EndpointSpec.inpaint_path`/`outpaint_path`. Mask convention in `app/domain/image_edit.py` — exact source-dims match (never resized), luminance ≥128 = editable; outpaint is expansion-only ≤4096 px with a documented placement anchor.
- Zustand rule: never return `?? []` / `?? {}` / `.map/.filter` inside `useApp` selectors — new ref each call = infinite re-render. Select the stable field, derive outside.
- Gotchas: Git Bash mangles `$_` and `/S` in PowerShell one-liners — use files or `//S`; headless Edge `--dump-dom` is unreliable here, use `scripts/cdp-diag.cjs`.
- Screenshots: `scripts/cdp-shots.cjs` (Edge on :9222 → `docs/m1-evidence/`); window capture `scripts/capture-window.ps1` uses PrintWindow (required for WebView2).

## Milestone state
- Completed milestones are tracked in `ROADMAP.md` (M0–M4.1 Phase 1–2B, C1–C1.5 slice 4, A1–A8, N-series timeline, U-5d-0b β3-B3.2 + β3-B3.3, RR-01). The canonical U-5d-0b program sequence and current stage dispositions live in `ROADMAP.md`.
- Every milestone stage runs under a separate explicit owner authorization. An architecture assessment or acceptance report is NOT implementation authorization; an accepted plan still requires a separate implementation authorization with its own bounded file-change list.

## Owner authorization workflow (U-5d-0b pattern)
- Bounded authorization: the owner names exactly which files may be created or modified; never exceed the authorized boundary — request approval for additional files instead.
- Exact-head merge: `gh pr ready <n>` then `gh pr merge <n> --merge --match-head-commit <sha>` — merge-commit only; no squash/rebase/auto-merge, no admin bypass, no branch deletion unless authorized.
- Merged-main verification: after merge, verify the actual merge commit parents/tree and observe the fresh push-event CI run; all six jobs (changes, frontend, tauri-check, package, backend 3.12, backend 3.14) must execute and succeed. Path-filtered skips on docs-only PRs are reported as skipped, never as executed.
- Formal closure: a milestone is technically accepted at merge; it is formally closed only after separately authorized closeout documentation merges and verifies on main. Baseline promotions are conditional on that verification.

## Protected regression and synthetic isolation
- Protected regression baseline: **1669** accepted cases (1308 original + 194 acquisition + 1 RR-01 + 0 RR-02 + 166 installation). This is a documented acceptance policy, not an executable manifest. Full backend collection is 4025 — the baseline is a subset of protected objectives, not the whole suite. Never delete, rename, skip or weaken a protected case without explicit owner approval.
- Synthetic runtime isolation: `rref:v0` (`runtime_reference.py`), `racq:v0` (`runtime_acquisition.py`), `rgen:v0` (`runtime_installation.py`) are isolated synthetic contracts — no production importer, no network, no database, no execution. Every envelope carries `production_trust: false`, `execution_eligible: false`, `operational_qualification: "unestablished"`, `trusted_enrollment: "unestablished"`, `installation_publication: "not_performed"`. Synthetic publication is not production installation publication.
- `test_a87_no_production_import_or_activation` recursively scans `backend/` and fails if the literal `runtime_acquisition` appears in any file not on its authorization list — do not bypass it via renames, indirect references or dynamic imports. Any protected-test transition requires explicit owner approval before editing the test.
- Migration head: `0030_u4`. Contracts `rref:v0`/`racq:v0`/`rgen:v0`/`rtq:v1`/`lcfg:v1`/`hwid:nv/v1`/`execbind:v1` and their canonical identities are preserved — no contract, migration or dependency changes without explicit authorization.
- Known inherited debt: seven Ruff violations in `backend/tests/test_m11.py` are an accepted disposition — preserve them; do not clean them up.
- Historical CI evidence, including failed run `46213955568` / job `141193702752`, is preserved and never reclassified. The existing evidence artifacts under `docs/` are preserved — do not delete them.
- Held work (never touch without separate explicit owner authorization): β3-B3.4 implementation (architecture assessed only), β3-B4 enrollment, β3-C/β3-D/β3-E qualification, M4.1 first real inference, C4 (47 human checks), C5, DeepSeek B2b live validation, G1/G3 governance, real provider calls, API expenditure, real runtime acquisition, production installation publication, AI runtime execution, trusted enrollment, production activation.
