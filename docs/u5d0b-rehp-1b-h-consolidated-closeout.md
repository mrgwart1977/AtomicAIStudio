# REHP-1B-H consolidated technical closure record (hardening program H12, H12-H1, H3-I, H3-II, H4)

Status of this document: consolidated closure documentation prepared under separate owner authorization (DEC-REHP-1066–1105). It covers **REHP-1B-H4 formal closure** and the **complete REHP-1B-H hardening program technical closure** as one consolidated record. Formal closure becomes **effective only** after separate owner acceptance, an authorized exact-head documentation merge, and fresh merged-main verification. Until then it is a prepared record, not an effective closure.

Authoritative evidence custody: `backend/governance-evidence/rehp1bh-closeout/` (Gate 0A checkpoint, R1–R24 dispositions, Stage P documentation freeze, Stage V static verification, candidate and stage-G records, custody manifest and outer receipt). Preceding stage custody: `rehp1bh12*` (H12), `rehp1bh3*` (H3 family), `rehp1bh4*` (H4), including each stage's acceptance directory, manifests and outer receipts.

## 1. Program overview

REHP-1B is the release-engineering hardening program implementing the accepted REHP-1A architecture: the **Execution Custody Guard (ECG) core** and the **shared publication foundation** — machine-enforced custody, budget, stop/revocation, association and evidence disciplines around every authorized engineering execution, plus the synthetic, non-production verification harness that exercises them.

The H-family is the implementation chain that delivered REHP-1B core under individually authorized, bounded stages. Every stage ran under a separate explicit owner decision with an exact file-change boundary, immutable candidates, exact-head merge and fresh merged-main verification. The program produced governance modules under `backend/governance/`, governance evidence procedures and contracts, and a Tier-2 governance regression family — none of it is production-facing, and none of it authorizes operational adoption.

Non-goals (unchanged): no operational adoption, no actual qualification, no trusted enrollment, no production activation, no process containment (ECG-PCT), no real provider submission, no dependency or environment changes.

## 2. Accepted implementation chain

Five immutable-candidate stages, each merged by exact-head merge and verified by a fresh merged-main CI run (push event, attempt 1, all six required contexts executed successfully):

| Stage | PR | Candidate head | Merge commit | Merged (UTC) | Merged-main CI | Identities added |
|---|---|---|---|---|---|---|
| REHP-1B-H12 — execution-safeguard hardening (ECG core) | #230 | `ac37dbeec7e523fb50e6afed74f887abdb162993` | `b6c84b28bbce53150eaa381ad47bf2139411a7ee` | 2026-12-06T19:21:42Z | `47690971399` | +36 |
| REHP-1B-H12-H1 — root-lock stop/revocation linearization | #231 | `06be95b6150836b8340f0c25a7f10c76eda4c62b` | `3628aa21e121c2fc7973f65f677c9654e0b1d101` | 2026-12-07T01:08:31Z | `47727033137` | +4 |
| REHP-1B-H3-I — execution custody core | #232 | `36b4c6eba31cb037c12ae54f1275153d5c37fc83` | `6feb456de85a8cc4e31adb8478d36b33d6521dc4` | 2026-12-07T05:04:49Z | `47753651771` | +29 |
| REHP-1B-H3-II — CI recovery binding and temporal association | #233 | `40863037f89ee03483e848b09278468d5b543f46` | `1d0647dde7b7e6e0e7170b2bc0c21c8a1122525a` | 2026-12-07T15:49:04Z | `47858711758` | +33 |
| REHP-1B-H4 — integrated synthetic verification (H4-IVS/v1) | #234 | `7c48da7385852cbf592c4772ecd7e6fb660b8981` | `9ca149498185522a21293b1df08e408f896c5565` | 2026-12-07T22:41:43Z | `47936776375` | +26 |

The chain is exact-ordered and unbroken: every merge commit's ordered parents are `[prior accepted main, exact candidate head]`, and every merge tree is identical to its candidate tree. All candidate branches and worktrees are preserved.

Accepted checkpoint: main `9ca149498185522a21293b1df08e408f896c5565`, tree `01d87df684751382b51aaf4143ed0c2d407c8f86`, accepted merged-main CI `47936776375` attempt 1 — all six contexts executed and succeeded; both backend canonical evidence archives retrieved, header-verified and byte-hashed.

## 3. Implemented safeguard capabilities

Delivered and exercised as isolated synthetic verification (Tier-2 governance tests — not protected members, not production code paths):

- **Execution lineage** — per-invocation lineage records with create-only transitions (authorization → reservation → fence-launch → running → exit observation → capture → terminal scope → associations → reconciliation).
- **Budget authority** — `backend/governance/budget_ledger.py`: allowance accounting, consumed-exhausted tracking, eligibility single-use enforcement.
- **Stop/revocation linearization** — stop commitments ordered against eligibility consumption, binding publish, CI marker publish and outcome publication; post-marker stops remain detective-only (no retroactive erasure).
- **Semantic input binding** — invocations bind to frozen argv, interpreter identity and environment identity; expectation discrepancies are recorded, not redefined.
- **Execution custody** — `execution_custody.py`: custody records, exit observations, capture dispositions, temporal provenance fields and resource bounds.
- **CI association** — `ci_association.py`: tested-merge/push binding to immutable event SHAs, artifact occurrence records, outcome records with claimed-vs-computed disposition verification.
- **Temporal custody** — `temporal.py`: temporal envelopes, causal ordering and machine-observed timestamp provenance.
- **Integrated synthetic verification** — H4-IVS/v1 (`fcc09c66`, 19 requirements IVS-01..19) exercised by scenarios S01–S26 across 26 regression nodes in `backend/tests/test_governance_ecg_hardening.py`, including barrier-synchronized concurrency and refusal-type assertions.

These capabilities are verified synthetic contracts. They do **not** establish operational readiness: process containment (ECG-PCT) is unimplemented, environment readiness is unestablished, and no integrated evidence evaluation or independent acceptance has occurred.

## 4. Requirements disposition

Classifications per the accepted register (`rehp1bh3-0-r1/requirement-evolution.json`, H4-IVS/v1 spec, stage records):

- **Implemented (ratified + enforced/exercised)**: the ECG core families — lineage, budget ledger, stop/revocation linearization, execution custody (records, exit observation, capture, temporal provenance, resource bounds), CI association (recovery binding, outcome, inherited eligibility, artifact occurrence), temporal association, UEM input-profile semantics, and H4-IVS-01..19 integrated verification scenarios.
- **Registered, not implemented / not ratified**: the historical expanded 329-node inventory and the proposed comprehensive 341-node inventory are preserved as inventories only; no dedicated invocation claimed. Proposed identifiers ECG-R45..R56 and amendments (ECG-R11-amend, ECG-R6-ext, TEI-ext, UEM-ext, AEC-scope-amend) remain as registered mappings from the H3 requirement matrix.
- **Proposed, never ratified**: prospective items recorded as proposals only.
- **Deferred**: deferred AEC corrections; CER and REHP-1D environment/dependency requirements; REHP-1E integrated independent acceptance; REHP-2..6.
- **Unsupported boundary (held)**: ECG-PCT Windows process containment — prerequisite for operational adoption, never implemented under this program.
- **Unavailable, not reconstructible**: the original historical V-enumeration text (see §5); IVS-01..19 are a distinct prospective identifier family and are not represented as recovered V text.

## 5. Findings and historical exceptions

All applicable findings through **F176** are reconciled with individual dispositions preserved (`rehp1bh4-acceptance/hx-activation-and-findings.json`, `rehp1bh4-acceptance/r1-r30-dispositions.json`, prior stage reconciliation records). No unresolved finding is declared corrected.

Historical owner-ratified exceptions preserved, occurrence-scoped, with no retroactive compliance claim:

- **HX-01** — the historical E1 and Formal B focused invocations on candidate `7c48da7` (frozen 11-file argv; actual 329-node inventory recovered; the original `175/175` expected-result discrepancy preserved, never redefined).
- **HX-02** — the two exact skip dispositions inside E1/Formal B (the ratified execbind conditional local exceptions under `local-windows-py3.14`).
- **HX-03** — candidate `7c48da7` creation at 19:21:26Z and the Formal A–E occurrences inside the unresolved post-E1 window (the mandatory-stop violation is preserved as a historical violation).
- **HX-04** — the single editable install `pip install -e . --no-deps` at ~20:02:30Z into `.venv-h4` (known effects enumerated; the install console is an owner-accepted permanent limitation).
- **HX-05** — the second Formal F occurrence (canonical `cebcef4c`, 4,888+17 skips/0 failures) accepted as technical evidence outside the original verification budget; the failed F-attempt1 preserved without successful-verification credit.
- **HX-06** — the existing non-force push, draft PR #234, initial PR CI run `47913810264/1` and artifact retrievals accepted as technical CI evidence; the underlying historical gate violation is preserved.

Earlier ratified exceptions remain preserved unchanged: DEC-623 recorded-only evidence classification, the H12 correction/E3/E4 allowances, the H3-II DEC-790/819 bounded otel-1.45.2 environment exception, and prior H0-era dispositions. These exceptions do not establish original authorization and do not authorize any future repetition.

## 6. Permanent evidence limitations

Preserved without reconstruction:

- The editable-install console bytes are permanently unavailable (F173; known effects enumerated — three site-packages artifacts, dist-info metadata, app-path mapping, zero dependency-version change; process-behavior details not inferred).
- The historical V-enumeration requirement text is unavailable (V1–V3, V5–V7, V9 unavailable-preserved; V4, V8, V10 label-only).
- H12 E3 console bytes and direct exit are unavailable; E1-R3/E2-R3 console bytes are unavailable (recorded-only classification under DEC-623).
- Historical environment provenance gaps recorded (F146/F147 inventories); the pre/post-install `.venv-h4` identities are distinct (F174).
- Early-stage CI canonical evidence derives from logs, not byte-archived canonicals; manifest/receipt schema variance across stages is recorded (earlier stages predate the outer-receipt convention).
- F176 is resolved reporting-only: the authoritative stop-manifest identity `7d70d56b…` @826 bytes is byte-verified; the `7d70d56d` prefix in the R3 report was a transcription typo, bound by the create-only corrective association.

## 7. Accepted regression baseline

Accepted baseline progression (all additions are Tier-2 governance infrastructure nodes; protected membership is constant):

| Checkpoint | Collection | CI passes/leg | Local passes | Focused | Tier-2 | Protected |
|---|---|---|---|---|---|---|
| Pre-program | 4,777 | 4,767 | — | — | 231 | 2,190 |
| H12 (`b6c84b28`) | 4,813 | 4,803 | 4,796 | — | 267 | 2,190 |
| H12-H1 (`3628aa21`) | 4,817 | 4,807 | 4,800 | — | 271 | 2,190 |
| H3-I (`6feb456d`) | 4,846 | 4,836 | 4,829 | 116 | 300 | 2,190 |
| H3-II (`1d0647dd`) | 4,879 | 4,869 | 4,862 | 149 | 333 | 2,190 |
| **H4 (`9ca14949`)** | **4,905** | **4,895** | **4,888** | **175** | **359** | **2,190** |

Focused-inventory tracking begins at H3-I (116); earlier rows report "—" rather than back-filling a different metric (the H12-H1 combined ECG/publication family was 87). The pre-program Tier-2 figure (231) is derived as 267−36; all other figures are attested in the stage promotion records.

Skips: CI 10 (established non-protected environment set), local 17 (6 ratified protected conditional exceptions + 11 non-protected environment skips). Migration head `0030_u4`. Membership SHA-256 `5aeb48be8d6078d023d5f4c0020e1519b846997869a50342b44254a83a19198a` and policy SHA-256 `d3b7d962e2e57be3fcbb534754a7463342e19a6de54fa8b05ceb6e91b357509b` are **unchanged and mechanically enforced** — all 2,190 protected members passed in both merged-main backend legs of run `47936776375`.

## 8. Focused inventory governance

Four distinct inventories, with exact membership digests (SHA-256 over the canonical sorted-JSON recipe):

- **Historical accepted H3-II focused inventory: 149 nodes** — digest `02fdec2f65bccc9ea4504d313e65fc02c8979de6fd9c3b588174329289a62032` (the seven-file selector at candidate `4086303`).
- **Accepted H4 core focused inventory: 175 nodes** — digest `22ef069119f88b7e27b5bdd95a2ada13627eb69d89d47ce0bbd9e51c4259017c` (149 ∪ 26 H4, disjoint union; ratified as the exact membership inventory).
- **Historical expanded execution inventory: 329 nodes** — digest `ec5e9bf16393536a82040cf344b8f09b0c3fe8abfced64aa0ecd1538d46d237d` (the actual frozen 11-file E1/Formal-B argv inventory; 303 pre-existing + 26 H4; **not** a superset of the 149 — set delta +166/−12).
- **Proposed comprehensive future inventory: 341 nodes** — digest `35b9ee9aa4d26a32bcf6ae55c0836bf61f3c13f101e4d71ec788942c461bb84f` (329 + 12 input_profile); registered as proposed, not ratified.

The twelve previously omitted `test_governance_input_profile.py` identities are recovered verbatim and preserved inside the accepted 175; they passed in local F-attempt2, both PR-CI backend legs, and both merged-main backend legs. Disposition projections on merged-main evidence: every inventory passes completely in CI (149/149, 175/175, 329/329, 341/341); the 329 and 341 carry 2 ratified execbind conditional local skips under `local-windows-py3.14`.

Execution honesty: no dedicated 175-node or 341-node invocation ever occurred. Full-suite executions (E1/Formal B argv = 329 inventory; Formal F = full suite) and read-only disposition projections are distinct classes of evidence and are recorded as such.

## 9. Environment and execution provenance

- **Pre-install identity** (`.venv-h4`, CPython 3.14.7 + 38 frozen wheels + `opentelemetry-api==1.45.3`, no editable link): binds E1, Formal B and Formal F-attempt1.
- **Install transition** 2026-12-07 ~20:02:30Z: single `pip install -e . --no-deps` into `.venv-h4` (HX-04); three site-packages artifacts + finder mapping `app` → h4 worktree; zero dependency-version changes.
- **Post-install identity**: binds Formal F-attempt2 (~20:03–20:38:14Z).
- **Formal A–E verify invocations** occurred in the between-window and are bound accordingly; no unchanged-environment claim is made.
- **Accepted local baseline**: the accepted local 4,888-pass result derives from the historical second Formal F invocation accepted under HX-05 (canonical `cebcef4c` @3,029,718 bytes binding `7c48da7`/`01d87df6`). No fresh post-merge local execution is claimed; the accepted merged-main verification rests on CI run `47936776375`.
- **CI environments**: `ci-windows-py3.12` (CPython 3.12.10, pytest 9.2.0) and `ci-windows-py3.14` (CPython 3.14.10, pytest 9.2.0); editable `pip install -e .` with `opentelemetry-api==1.45.3` confirmed in both merged-main backend job logs.

## 10. Evidence chain

Authoritative custody manifests (all programmatically assembled, digests measured; outer receipts bind each manifest where the convention applies):

| Stage record | Manifest SHA-256 | Bytes | Entries |
|---|---|---|---|
| H4 original mandatory stop (rehp1bh4/) | `7d70d56bb446dcb8d9a0122d57da277f0e2a56603c160233d192eb981a7266a0` | 826 | 3 |
| H4-0 readiness assessment (rehp1bh4-0/) | `e717c5f26bd4733afb0534e93a8196c482515823008c87604731d58399ca3e42` | 9,174 | 26 |
| H4-0-R1 reconciliation (rehp1bh4-0-r1/) | `24f9964d8c6a438b7e79a9b23fef73ac3986f739f64dfdbc40f1fd8f5445ef82` | 2,244 | 10 |
| H4-R1 mandatory stop (rehp1bh4-r1/) | `7501b5b35e521be09d27ebc2d21b3a8d74b26ae393de687fe85b4fba6eaa099c` | 636 | 2 |
| H4-R2 provisioning/recovery (rehp1bh4-r2/) | `dfc084ab9de16361853311d252b0ef5ffb0121e5ccfb88a8485c598e891fca1e` | 1,218 | 6 |
| H4-R3 reconciliation (rehp1bh4-r3/) | `29adb494871de6aff7c84d19c01d5b4c5d0b0d4384fb1de149b20faa6fbc3bd9` | 1,061 | 4 |
| H4 implementation (AtomicAIStudio-h4 worktree rehp1bh4/) | `5ed78a1283eabc4560c11322dece8947ef425580e5c31e7e8a68c682aecc0626` | 4,169 | 24 |
| H12 acceptance (rehp1bh12-acceptance/) | `4855c620c118d3e31d8d9ead03aa593f9b16e23c4afa1119f3eeda7bfb8c3e34` | 1,155 | 5 |
| H12-H1 acceptance (rehp1bh12-h1-acceptance/) | `4db6483041b7a294a7cc23fcf2507bd9efcd991dad1672629fdbc5287b680e66` | 1,548 | 6 |
| H3-I acceptance (rehp1bh3-i-acceptance/) | `7f7bbd119316944cc075672e1d2bdd575ab4c49250e1b32782f39838475f5190` | 2,679 | 11 |
| H3-II acceptance (rehp1bh3-ii-acceptance/) | `a5495ff4daa070aae68b7bd4d41d1e869810529b061987f00c8a3e419542e2f5` | 3,410 | 6 |
| H4 acceptance (rehp1bh4-acceptance/) | `60e4f08a136b3d52de45ec304ebcda42f0b6d8e11e8c01438ead226b509ff3d5` | 3,807 | 17 |

All 45 acceptance-manifest retained entries re-hash exactly at this record's preparation; the H4 acceptance manifest's 17 entries include both merged-main backend canonicals (sha256 `e2f23d0e…`/`72cc0e52…`, 3,028,596 bytes each), both job logs and the NSIS installer archive. Full 64-hex digests and byte sizes live in the custody manifests; abbreviations above are narrative-only.

## 11. Operational limitations

Outstanding prerequisites before any operational adoption, real external submission, actual qualification or production activation — all preserved as holds:

- **ECG-PCT** — Windows process containment: unresolved prerequisite; never implemented under this program.
- **REHP-1C-IV** — integrated evidence observation and evaluation: the next separately gated implementation milestone.
- **REHP-1D** — environment readiness, dependency provenance and CER requirements.
- **REHP-1E** — integrated independent acceptance: required; no self-acceptance claim is made anywhere in this record.
- **G1-R1** — attributable identity and least-privilege enforcement: mandatory before any trusted enrollment, operational qualification or production activation; not implemented.
- **CIPR** — CI performance reliability: recorded high-priority; merged-main backend durations observed (H4: 3.12 42m44s / 3.14 58m06s; tightest historical headroom H3-I 3.12 9m52s under the 75-minute ceiling) — no causation or stable-improvement claim.
- All unrelated development holds persist: actual qualification, M4.1 first real inference, C4 (47 human checks), C5, DeepSeek B2b live validation, provider calls and spending, real model acquisition and runtime execution, trusted enrollment, production publication and activation, RR-05, D2–D8, GOV-R1.

## 12. Future roadmap

The next separately gated implementation milestone is **REHP-1C-IV** (integrated evidence observation and evaluation). Ordering is preserved: ECG-PCT precedes REHP-1D and any integrated operational adoption; REHP-1E independent acceptance gates formal program acceptance; REHP-2–6, CIPR diagnostics/implementation and G1-R1 remain separately authorized stages. Nothing in this record advances, implies or authorizes any of them.

## 13. Closure effectiveness

REHP-1B-H4 is **technically complete** — candidate accepted, exact-head merged, fresh merged-main verified and baseline promoted. This document requests consolidated formal closure of H4 and the complete REHP-1B-H hardening program. That closure becomes **effective only** after this documentation PR is separately accepted, merged by an authorized exact-head merge, and verified on a fresh merged-main CI run — it is not effective at this commit.

Formal closure would acknowledge: the accepted implementation chain PRs #230–234; the promoted 4,905-identity baseline with unchanged protected membership 2,190/23 files and unchanged policy; the four-inventory classification (149 historical, 175 accepted core, 329 historical expanded, 341 proposed); all findings through F176; all historical exceptions including HX-01–06; all permanent evidence limitations; and all remaining operational prerequisites and holds — with the five non-activation declarations fully preserved: `production_trust: false`, `execution_eligible: false`, `operational_qualification: "unestablished"`, `trusted_enrollment: "unestablished"`, `installation_publication: "not_performed"`.
