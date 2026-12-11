# REHP-1C-IV consolidated technical closure record (investigation-verification program IV-0, IV-A, IV-B)

Status of this document: consolidated closeout documentation prepared under separate owner authorization (DEC-REHP1C4D-OD64, Option B). It records the technical acceptance of the **REHP-1C-IV investigation-verification program** — the evidence observer, the AEC integrated evaluator and their ratified inventories. Formal closure becomes **effective only** after separate owner acceptance, an authorized exact-head documentation merge and fresh merged-main verification. Until then it is a prepared record, not an effective closure. IV-D formal closure remains held.

Authoritative evidence custody: `backend/governance-evidence/rehp1civ*/` — 64 governed packages / 284 manifest entries through OD63 (sealed custody manifests and receipts per package). Key stage packages: `rehp1civ0/`, `rehp1civ0-r1/` (IV-0 assessment and ratifications), `rehp1civ-a/` and `rehp1civ-a-r5*` (IV-A implementation and closure), `rehp1civ-b-scope/` (OD57), `rehp1civ-b-implementation/` (OD58, historically BLOCKED — preserved), `rehp1civ-b-implementation-r1/` (OD59 recovery), `rehp1civ-b-publication/` (OD60), `rehp1civ-b-integration/` (OD61), `rehp1civ-b-acceptance/` (OD62), `rehp1civ-d-scope/` (OD63).

## 1. Program overview

REHP-1C-IV is the investigation-verification stage of the REHP-1C release-engineering program: investigation and correction of the R5 cancel-failure findings, delivery of the governance evidence-observation substrate, and delivery of the AEC integrated evaluator — all as pure, non-production, non-executing governance capabilities.

The program ran under the staged Alternative D plan (OD-1), the ratified three-file implementation boundary (OD-2), seven verbatim ratified schemas (OD-3), B15 bounds (OD-4), sensitive-evidence policy R-S1..R-S9 (OD-5), the ratified 45-node test inventory (OD-6), the AEC-R13..R15 deferral (OD-7) and staged two-candidate implementation (OD-8). Planning identifiers IVB-P01..P20 remained subordinate to these originating authorities.

Non-goals (unchanged): evaluator results are non-authoritative (`owner_acceptance` literal `NOT_EVALUATED`); no execution eligibility, provider activation, production permission or owner decision is conferred by any evaluation output.

## 2. Accepted implementation chain

| Stage | PR | Candidate head | Merge commit | Merged (UTC) | Merged-main CI | Identities added |
|---|---|---|---|---|---|---|
| REHP-1C-IV-A — evidence observer (`evidence_observe.py` + 12 N_A nodes) | #237 | `7f88cbbc1d9278d6d7f4fe735c98108bd7e41fc0` | `d9a137cd979ce04de7c922af1fc6965727f097c8` | 2026-12-09T01:25:56Z | `48204783673` | +12 N_A |
| REHP-1C-IV-B — AEC integrated evaluator (`aec_eval.py` + 33 N_B nodes) | #245 | `f7bb5514bce74fbcb38ca7c3f9a02407297fc531` | `0f73761c17b4fad6cd7771f7cced53fc0dafc1cc` | 2026-12-11T03:52:47Z | `48709067230` | +33 N_B |

Both merges are exact-head merge commits whose ordered parents are `[prior accepted main, candidate]` (IV-A: `[15367c35, 7f88cbbc]`; IV-B: `[23ba4f48, f7bb5514]`) and whose merge tree equals the candidate tree. The IV-B merged tree is `bc5991fd6711af7d6b8d5c8817bd7544361f2251`. All candidate branches and worktrees are preserved.

Active substantive checkpoint: main `0f73761c17b4fad6cd7771f7cced53fc0dafc1cc`, tree `bc5991fd6711af7d6b8d5c8817bd7544361f2251`, qualifying occurrence `48709067230/1` (push event, attempt 1 — all seven required contexts executed and succeeded; `ci-accept/v2` disposition PASS).

## 3. Delivered capability boundary

The ratified cumulative boundary is exactly three files, all present on the accepted tree:

- `backend/governance/evidence_observe.py` — blob `fb9cca65` — bounded, read-only evidence observation producing `observe-plan/v1` / `observe-record/v1` records under the R-S1..R-S9 sensitive-evidence policy (default-deny, metadata allowlist, digest withholding, opaque refs).
- `backend/governance/aec_eval.py` — blob `89412b19` — the L3 integrated evaluator `evaluate_integrated`: `aec_eval-input/v1` validation, B15 bounds, requirements projection into `aec-requirements/v1` and `tei-input/v1` (per-schema field sanitization), verbatim delegation to the existing L2 `aec.evaluate` and `tei.evaluate`, integrated dimensions, merged findings, coverage disclosure, provenance and result digest under `aec_eval-result/v1`.
- `backend/tests/test_governance_aec_eval.py` — blob `00bd7640` — 45 ratified identities: 12 N_A observer nodes (IV-A) + 33 N_B evaluator/integrated nodes (IV-B).

Contract properties preserved: input-supplied observation records (nullable `observation` section, bound 4,096; null discloses `observation_inventory=unobservable`); S1–S7 schema verbatim fidelity; determinism within established input and observation boundaries; import boundary `{re, aec, evidence_schema, tei}` in the evaluator — no execution-authority coupling; no modification of existing L2 modules; existing TOCTOU residual disclosure retained (observation does not guarantee unchanged external state). AEC-R13 through AEC-R15 remain deferred and unactivated.

## 4. Ratified inventory and verification accounting

Ratified IV inventory: **45 unique identities** (digest `b1a6de07`) = 12 N_A + 33 N_B. Qualifying provider IV outcomes: 45 × 4 backend legs (OD60 PR legs + OD61 merged-main legs) = **180/180**. OD59 supplementary local: 45/45. Combined qualifying IV outcomes: **225/225** — repeated outcomes, not additional identities.

Mandatory regression inventory (32 distinct nodeids, `rehp1civ-a-pcs4d/f-pcs4-10-mandatory-identity-table.json`): 32 × 4 provider legs + 32 supplementary local = **160/160** qualifying outcomes.

Collection reconciliation: every qualifying occurrence collected exactly **4,968** identities; the five qualifying collection sets (OD59 local + four provider legs) are byte-identical — canonical set SHA-256 `f6b72fad7b30289c6a28eb36f1f5dd6abd4ea1867ca9fb7bf95b3b7b75bb49d8`. Reconciliation 4,935 + 33 authorized N_B = 4,968; zero unauthorized additions, removals, renames or duplicates.

## 5. Historical failures and recovery (preserved, never reclassified)

- **Original OD58 Formal F — permanently FAILED**: 4,968 collected, 4,950 passed, 17 skipped, 1 failed, exit 1. Failed identity: `tests/test_m4_0_1.py::test_bundled_binary_resolves_and_is_lgpl` — mandatory-regression entry 20 (category "isolation", authority "M4.0.1 bundled-FFmpeg"). Mechanism established: the bundled fixture `backend/vendor/ffmpeg/bin/ffmpeg.exe` is an untracked fetched artifact absent from the new isolated worktree, so the resolver fell back to PATH (`source="path"`). Candidate non-causality is a supported inference (change-inventory proved the diff touched exactly two authorized files).
- **Preserved alongside**: the original incorrect mandatory-membership claim and its additive correction record; the GR-95 planning defect (predeclared plan wrongly declared the fixture unnecessary); the original mandatory stop under P15/P16.
- **OD59 supplementary recovery**: environment-only correction (approved sha256-pinned fixture copied; archive `b0981aea…`, exe `fcdcbcb2…`); `OD59-F-SUPPLEMENTARY-01` exit 0 — 4,951 passed / 17 skipped / 0 failed; unchanged candidate `f7bb5514`.
- Earlier program failures preserved unchanged: original R5 and R5.5 failures, V5-R551 mandatory stop (closed by supersession, not reclassification), F237/F238/RC-U/F243 dispositions, F264 permanent limitation, RC-U historical root cause, historical authorization noncompliance.

## 6. Accepted authority state

- Collected baseline **4,968** (historical 4,905 / 4,932 / 4,935 preserved); promoted under DEC-REHP1C4BI-OD62.
- Tier-1 mechanical membership **2,190 + 12 N_A** — unchanged; `protected_manifest` and `disposition_policy` ratified digests unchanged; governance executable inventory 79.
- Tier-2 descriptive inventory **404 identities across 14 files** — accepted under OD62.
- Frozen skip approvals unchanged; 10-identity provider skip set and 17-identity local set recorded; zero new approvals.
- Alternative A+ native governance preserved: ruleset `26991619`, seven required contexts @15368, strict checks, SHA pinning, empty standing bypass inventory, AT-01..AT-10.

## 7. Permanent limitations and non-activation boundaries

Preserved without reconstruction or waiver: F264 permanent missing-ffmpeg-diagnostic limitation; RC-U unestablished historical root cause; historical authorization noncompliance; shared-principal limitation (AT-10); candidate-controlled workflow trust; provider-origin and duplicate-context limitations; evidence-durability limitations; evaluator TOCTOU disclosure; observation coverage bounded by the R-S policy.

No result of this program grants owner approval, execution authority, publication authority, production activation, provider calls or spending. Actor separation remains closed by owner-accepted non-implementation (RGH-1C5); RGH-1D integrated acceptance remains open; Track A permanent durability remains deferred under OD56 (all OD57–OD64 evidence assigned to its future archive scope).

## 8. Remaining acceptance conditions and next dependency

IV-D remaining conditions: separate owner acceptance of this consolidated documentation, authorized exact-head documentation merge and fresh merged-main verification, followed by a separately authorized formal closure record. Until all three complete, IV-D remains open and no closeout is claimed.

Next originating substantive dependency: **REHP-1D** (environment identity and readiness; separately held). Also held in parallel: REHP-1B-H consolidated formal closure merge, remaining REHP implementation, AEC-R13..R15, C4 (47 human checks), M4.1, C5, DeepSeek B2b, G1/G1-R1, RR-05, Requirement-4 dynamic coverage, original worktree disposition, production, release, external AI provider calls, unapproved downloads and spending.
