# U-5d-0b β3-B3.3 — Versioned Synthetic Installation and Failure-Safe Publication

Consolidated technical acceptance and handoff record. This document is the
single canonical closeout for β3-B3.3 and the consolidated formal
documentation closure record for RR-02.

- Repository: `mrgwart1977/AtomicAIStudio`
- Accepted merged-main checkpoint: `5854e021f47340bcdadd1cb0241c8dad547c4722`
- Accepted merged-main tree: `df60eac75cc1965a92d72e7049d4836ead8567d3`
- Status: technically accepted, exact-head merged, merged-main verified.
  Formal closure and baseline promotion remain owner-gated (§30).

---

## 1. Executive closure summary

β3-B3.3 delivered a versioned synthetic runtime-installation foundation
(`rgen:v0`): full SHA-256 generation identity, canonical generation
descriptor, filesystem-only synthetic installation inside an isolated
`runtime-gens` namespace, same-volume Windows-first create-only
publication, generation-specific publication records, explicit
physical-plus-logical commit semantics, failure-safe
uncertain-publication handling, N1/N2/N3 acceptance hardening, R7-BR
bounded publication-metadata association reads, and observational
reconciliation — all under preserved production non-activation
declarations. The work merged via PR #199 at `5854e021` after a
controlled integration of accepted RR-01/RR-02 recovery main at
`1181a4c3`, with immutable combined local regression and fresh
merged-main CI both green.

166 permanent installation regression cases were added; the proposed
post-closure protected baseline is 1669 (effective baseline remains
1503 until the separately authorized closeout merge and merged-main
verification).

## 2. Owner authorization history

Each stage ran under a separate explicit owner authorization:

1. β3-B3.3 implementation authorization (foundation commit `f647237`).
2. First bounded-correction authorization (`10bb169`).
3. N1/N2/N3 acceptance-hardening authorization (`ecd18da`).
4. RR-01 recovery acceptance, protected baseline 1502→1503 promotion,
   RR-02 closure disposition, and R7-BR bounded correction
   authorization (`6bbc0a1`).
5. R7-BR conditional technical acceptance and controlled main
   integration authorization (`1181a4c3`).
6. Final β3-B3.3 technical acceptance, exact-head merge and
   merged-main verification authorization (`5854e021` via PR #199).
7. This consolidated formal closure documentation and conditional
   baseline-promotion preparation authorization (this document).

## 3. Exact accepted repository identities

| Identity | Value |
|---|---|
| Accepted merged-main commit | `5854e021f47340bcdadd1cb0241c8dad547c4722` |
| First parent (accepted recovery main) | `200947514f312acc70ae07536fb6187e325030a3` |
| Second parent (integrated installation head) | `1181a4c3ec35eb045812ca9a200fb4e14c3331a9` |
| Merged-main tree | `df60eac75cc1965a92d72e7049d4836ead8567d3` |
| Original installation ancestry base | `cf7672f2d80a617b643b201104a8d781558ee185` |
| Migration head | `0030_u4` (`app/db/alembic/versions/0030_u4_compat_verdicts.py`) |
| Repository ruleset | `26991619` |
| Installation production blob | `ebb8f7143c9308f47b28d252882a8a778463634c` |
| Installation test blob | `a210eeb5525dfad64e66c0e71e25bb66f44217a0` |

PR dispositions: #199, #200, #201, #202 all merged and closed.
Installation branch `feat/u5d0b-beta3b3-3-installation-foundation`
retained at `1181a4c3ec35eb045812ca9a200fb4e14c3331a9`.

## 4. Original milestone objectives

Deliver a filesystem-only, versioned **synthetic** installation
foundation for the U-5d-0b runtime track: deterministic generation
identity, integrity-verified installation under an isolated namespace,
create-only failure-safe publication with explicit commit evidence,
lock-guarded lifecycle, observational reconciliation — without
production activation, runtime execution, or trusted enrollment.

## 5. D1–D7 architecture decisions (accepted scope)

- **D1 — Versioned synthetic generation identity.** Full SHA-256
  generation identity; canonical `rgen:v0` descriptor.
- **D2 — Filesystem-only synthetic installation.** Isolated synthetic
  namespace (`runtime-gens/<key>/<flavor>/generations/<gen_id>`);
  same-volume publication restrictions; no active-generation
  selection pointer.
- **D3 — Verified installation inputs.** Independent acquisition
  identity recomputation; expected managed-member inventory
  derivation; reference and member integrity validation; bounded
  metadata and member verification.
- **D4 — Windows-first create-only publication.** Generation-specific
  publication records; explicit physical (namespace rename) and
  logical (create-only record link) commit semantics; `os.link`
  create-only — `os.replace` never used for the final record.
- **D5 — Operation-bound commit evidence.** Explicit commit evidence
  distinguishing no-link / linked / confirmed; uncertain-publication
  handling; historical confirmed-commit preservation; foreign-file
  preservation; identity-bound cleanup.
- **D6 — Lock lifecycle.** Root leases and atomic component locks;
  actual cross-process exclusion; deterministic resource closure.
- **D7 — Observational reconciliation.** Restart/post-commit
  verification observes and reports; never silently adopts, repairs
  or deletes foreign state. Production non-activation throughout.

## 6. R1–R7 implementation requirements (accepted scope)

- **R1** — Canonical generation descriptor + full SHA-256 identity.
- **R2** — Acquisition identity recomputation + expected member
  inventory validation (bounded).
- **R3** — Staged, verified, same-volume namespace publication.
- **R4** — Create-only generation publication + per-generation
  publication records.
- **R5** — Failure-safe publication: uncertain state on unconfirmed
  evidence; no fabricated fsync/link claims.
- **R6** — Lock-guarded operation lifecycle + cross-process
  exclusion.
- **R7** — Observational reconciliation + resource bounds — the
  R7-BR bounded association-read correction hardened the
  publication-record association read (§10).

## 7. Initial implementation delivery

Commit `f64723702f37d606e25b7bd0e0cc6e5d0d4bdaa4`
(`feat(u5d0b): β3-B3.3 versioned synthetic installation foundation`),
base `cf7672f2d80a617b643b201104a8d781558ee185`: two files —
`backend/app/domain/runtime_installation.py` and
`backend/tests/test_runtime_installation_u5d0b3b3.py` — with 111
initial regression cases.

## 8. First bounded correction

Commit `10bb16993a8dbd1a8dcd07c60db7051a9e073283`: bounded corrections
covering Windows-first create-only publication boundary,
generation-specific create-only publication records, canonical
acquisition identity recomputation, and active-operation root-lease
protection. Regression collection 111→153 (+42). These were source-
and review-established corrections of the initial delivery, applied
inside the same two-file boundary.

## 9. N1/N2/N3 final hardening

Commit `ecd18da1ee5768ea3197036e882aafdd3c90894d`: acceptance-hardening
corrections, regression collection 153→160 (+7).

- **N1 — Publication record identity.** Identity bound to the
  original writing handle (`os.fstat` inside the exclusive `"xb"`
  open, capturing `(st_dev, st_ino)`); pre-link pathname
  re-association; post-link identity + complete-content association;
  create-only record linking; foreign inode and foreign content
  preserved; identity-bound temporary-record cleanup (unlink only
  when the current path still owns the written identity).
- **N2 — Commit evidence.** Operation-associated link evidence
  recorded immediately after the create-only call; distinction
  between not-linked / linked / confirmed; no content-only adoption
  of foreign publication records; explicit uncertain-publication
  disposition; historical confirmed commit preserved and never
  downgraded by a later reporting failure; current-record integrity
  reported distinctly (`post_commit_<class>`).
- **N3 — Lock lifecycle.** Atomic component-lock lookup, creation and
  nonblocking acquisition under the registry guard; active lock
  preserved during reset; root-to-component ordering; actual
  cross-process exclusion; deterministic release.
- **Probe A/B/C** — permanent regression coverage retained.

## 10. R7-BR resource-bounding correction

Commit `6bbc0a1f8fcc63bf998804a876c10078dd1c91f5`
(`fix: bound runtime publication record association reads`), parent
`ecd18da`, tree `c0bc5c3c94dd344262feb46ebd59e08b580c4a4a`.

- **Material finding.** `_path_association()` performed an unbounded
  `path.read_bytes()` — a foreign oversized or concurrently growing
  record could force an unbounded read — plus a path-stat → re-open
  identity window.
- **Accepted correction.** Preliminary expected-size validation
  (`len(raw) > _MAX_METADATA_BYTES` or `st.st_size != len(raw)` →
  refuse); single `open(path, "rb")`; opened-handle `os.fstat`
  verification (regular file, `(st_dev, st_ino)` identity, size);
  bounded actual read of `len(raw)+1` bytes — maximum requested
  65537 for the 64 KiB bound, derived from the expected record
  length, never the untrusted file size; complete byte-equality
  verification; fail-closed `missing`/`not_file`/`replaced`/
  `modified`/`unreadable` classification preserved; deterministic
  `with`-block resource closure; `OSError` (incl. close failure)
  → `unreadable`, never false success. N1/N2/N3 semantics preserved.
- **Regression cases (160→166, +6).**
  `backend/tests/test_runtime_installation_u5d0b3b3.py`:
  - `::test_g153_oversized_tmp_record_refused_no_unbounded_read` (RB1)
  - `::test_g154_oversized_record_association_no_unbounded_read` (RB2)
  - `::test_g155_growth_after_size_check_bounded_read` (RB3)
  - `::test_g156_opened_handle_identity_mismatch_refused` (RB4)
  - `::test_g157_metadata_boundary_accept_and_refuse` (RB5)
  - `::test_g158_read_and_close_failure_no_false_association` (RB6)
- `test_g99_module_isolation_source_audit` allowlist extended with
  stdlib `stat` (required for handle `S_ISREG`); all other isolation
  restrictions preserved.
- **Scope.** Bounded application-level association-read payload — not
  a process-wide memory guarantee nor a comprehensive adversarial
  filesystem guarantee.

## 11. Q1 bounded diagnostic disposition — PASS

Targeted inspection of `_path_association()` and its publication-
record callers (tmp pre-link ~L1262, record post-link ~L1311,
exceptional-commit integrity ~L1512/L1521) plus a non-persistent
diagnostic (temporary fixtures, no tracked modifications):

- Pre-open replacement → `replaced` (refused).
- Byte-identical foreign inode introduced between association and
  `os.link` → `unconfirmed` / `publication_record_identity_mismatch`
  / `record_replaced` — post-link association catches the foreign
  linked inode; foreign evidence preserved.
- Invalid foreign metadata → `association_invalid`.
- Record swapped between link and post-link verification →
  `unconfirmed` / `record_replaced`.
- Post-commit replacement → detected by independent current-path
  association (`post_commit_replaced` mechanism).
- Windows mid-open replacement attempt: under the tested filesystem
  and handle-sharing conditions, unlink/rename was **denied while the
  handle remained open** (PermissionError → `tmp_unreadable`,
  fail-closed). Observed under tested conditions only — no claim of
  universal impossibility across all Windows filesystems or
  configurations; no POSIX publication claim.

Disposition: existing association semantics require the *verified
object* (identity + content on the opened handle); every durable
consequence (linked inode, committed record, integrity reporting) is
re-verified against the current path by the next established
association. No additional correction implemented.

## 12. Q2 immutable regression disposition — resolved

- Standalone branch regression (supporting evidence, not a strictly
  immutable final-tree run): 4024 collected, 4010 passed, 14 skipped,
  zero failures/errors — with disclosed g154/g156 instrumentation
  refinements during execution.
- Resolving immutable combined regression on commit `1181a4c3` /
  tree `df60eac7` (frozen before collection; identical post-run):
  **4025 collected, 4011 passed, 14 skipped, zero failures, zero
  errors, zero teardown errors** — 1909.79 s, Windows 11,
  Python 3.14.7, pytest 9.2.0, approved bundled FFmpeg `n9.0.2` /
  `win64-lgpl-shared-9.0`. No tracked modifications during
  collection or execution. Local Python 3.12 execution not claimed.

## 13. RR-01 reliability and recovery history — formally closed

Protected backend regression reliability intervention (test-only):

- **B1** — background monitor test isolation (lock-serialized RAM-
  callback isolation for the armed request-path psutil raiser).
- **B2** — deterministic queued-job cancellation (claim seam).
- **B3** — condition-driven background monitor observation replacing
  a fixed sleep window.

Permanent protected regression:
`backend/tests/test_commit_evidence_u5c1b.py::test_ep_raiser_isolates_background_pressure_check`.

Identities: implementation merge `9ed759e` (PR #200); documentation
commit `efbf134`; documentation merge `09b58cd` (PR #201). The
merged-main verification of the docs checkpoint was initially blocked
(§14); owner recovery acceptance followed the verified recovery
checkpoint (§16). Effective baseline promoted 1502→1503. RR-01 is
formally closed — not reopened; its permanent regression is counted
once.

## 14. Historical failed RR-01 closeout CI — preserved, not reclassified

- Run `46213955568`, attempt 1 (`push`, head `09b58cd`).
- Failed backend Python 3.14 job `141193702752`.
- Failed test
  `backend/tests/test_m11.py::test_second_backup_op_rejected_while_running`:
  the second backup export was accepted (`status: "committed"`)
  instead of returning HTTP 409.
- Source-established susceptibility: observe-then-act race between
  running-state observation and second-operation admission.
- The exact historical scheduling interleaving was **not**
  reconstructed; the failed execution is preserved as failed — the
  recovery association rests on the later verified corrected
  checkpoint (§16).

## 15. RR-02 B4 and B5 documentation

- **B4 — observed failure correction.** The merged-main 3.14 job
  above exposed a test-design observe-then-act race:
  `test_second_backup_op_rejected_while_running` polled for `running`
  then posted a second export expecting 409, but the first job could
  complete in the gap. Correction: deterministic gate on the real
  worker-thread export path (entry event + bounded release wait,
  explicit timeout failure, finally-guaranteed release), genuine
  durable `running` state verified via `session_factory`, strict
  HTTP 409 + `"already"` detail, exactly one admitted backup job,
  normal completion after controlled release. Commit `49c1ed47` —
  zero production changes.
- **B5 — preventive hardening (never observed failing).** Adjacent
  source-established susceptibility in `test_cancel_export_mid_run`:
  same seam — real running export held at the gate, real HTTP 200
  cancel → `cancelling`, durable `cancel_requested` verified,
  release → production cancellation checkpoint → terminal
  `cancelled`, no `*.partial`/`*.staging` residue, subsequent export
  succeeds. Commit `2b9fd86`. Not a reproduced historical defect;
  no mocked cancellation outcomes; no production changes.
- **Aggregate RR-02 boundary:** `backend/tests/test_m11.py` only,
  +89/−11 vs `09b58cd`, zero new collected cases, zero removed cases,
  zero weakened objectives.

## 16. RR-02 recovery identities — technically complete

- B4 commit `49c1ed47dc9de454f06f3c5914f0ed3dbb8e181e`;
  B5 commit `2b9fd861fcc05e8b5dd4178d9d0ff733e1501c1e` (PR #202).
- RR-02 exact-head CI `46227524585` (merge-ref tested tree
  `20a516e1`).
- Recovery merge `200947514f312acc70ae07536fb6187e325030a3`
  (parents `09b58cd` + `2b9fd86`), tree
  `20a516e1ca8fce70bc6f93de57be950a48cc65f3`, merged 2026-11-29T13:40:18Z.
- Recovery merged-main CI `46268687251` (attempt 1, push): all six
  jobs success — changes `141364417603`, frontend `141364467943`,
  tauri-check `141364467904`, package `141364467860`, backend 3.14
  `141364467866` (3849p/10s/0f, 2841.43s), backend 3.12
  `141364467853` (3849p/10s/0f, 3432.14s).
- Owner subsequently accepted recovery main and granted RR-01 formal
  recovery closure (§13).

## 17. RR-02 consolidated formal documentation closure

RR-02 is technically accepted, exact-head merged, and recovery
merged-main verified. This document is its consolidated formal
documentation closure record; no standalone RR-02 documentation PR is
required. The closure becomes effective only after this consolidated
documentation PR is separately authorized, merged and verified on
main (§30). No RR-03; no further preventive reliability expansion.

## 18. Controlled main integration evidence

- Accepted recovery main `20094751`; pre-integration installation
  head `6bbc0a1`.
- Verified synthetic CI merge-ref `8379d5d0ce9cdcdf9dffb412bc1ded9749b18618`
  (parents `20094751` + `6bbc0a1`, tree `df60eac7`) — provisional
  combined CI `46281347551`, both backends 4025c/4015p/10s.
- Actual integration commit
  `1181a4c3ec35eb045812ca9a200fb4e14c3331a9`, parents `6bbc0a1`
  (first) + `20094751` (second); clean merge, zero conflicts; tree
  `df60eac7` — **byte-identical** to the synthetic merge-ref tree.
- Installation blobs `ebb8f71`/`a210eeb` preserved; all main-side
  content byte-identical to `20094751`; complete RR-01/RR-02
  ancestry; zero additional implementation changes.
- Fresh integrated-head CI `46291801908` (attempt 1, pull_request):
  merge-ref `0d41d26c29199c6a24250931a485618b1d9f4ed9` (parents
  `20094751` + `1181a4c3`), tested tree `df60eac7`. Executed success:
  changes `141436841780`, backend 3.12 `141436901766`, backend 3.14
  `141436901654` (each 4025c/4015p/10s/0f/0e). Path-filter skipped:
  package `141436903337`, tauri-check `141436903610`, frontend
  `141436903648` — not characterized as executed.

## 19. Complete installation implementation ancestry

Implementation commits (above base `cf7672f`):

1. `f64723702f37d606e25b7bd0e0cc6e5d0d4bdaa4` — initial implementation.
2. `10bb16993a8dbd1a8dcd07c60db7051a9e073283` — first bounded correction.
3. `ecd18da1ee5768ea3197036e882aafdd3c90894d` — N1/N2/N3 hardening.
4. `6bbc0a1f8fcc63bf998804a876c10078dd1c91f5` — R7-BR correction.

Controlled integration merge: `1181a4c3` (parents `6bbc0a1` +
`20094751`, tree `df60eac7`) — brings the complete accepted main-side
reliability history (RR-01 impl `9ed759e`, docs `efbf134`/`09b58cd`,
RR-02 `49c1ed47`/`2b9fd86`, recovery merge `20094751`, and all
earlier main ancestry) into the branch — the integrated history is
far more than five commits.

Final PR merge: `5854e021` (§20). Synthetic CI merge-ref commits
(`8379d5d`, `0d41d26c`) are verification constructs, not branch
commits — commit identities differ, trees are equivalent.

## 20. Exact-head installation merge and merged-main verification

- Command: `gh pr merge 199 --merge --match-head-commit
  1181a4c3ec35eb045812ca9a200fb4e14c3331a9` — merge-commit strategy
  only; `gh pr ready 199` performed the authorized ready transition.
- Merge commit `5854e021f47340bcdadd1cb0241c8dad547c4722`, timestamp
  `2026-11-29T19:24:54Z`, parents `20094751` + `1181a4c3`, tree
  `df60eac7` — byte-identical to the accepted integration tree.
- Branch retained at `1181a4c3`.
- Final diff vs first parent: `runtime_installation.py` +1993,
  `test_runtime_installation_u5d0b3b3.py` +2803 — two files, 4796
  additions, zero deletions, zero unrelated changes; blobs
  `ebb8f7143c9308f47b28d252882a8a778463634c` /
  `a210eeb5525dfad64e66c0e71e25bb66f44217a0`.
- Fresh merged-main CI `46300768656` (attempt 1, `push`, checkout
  `5854e021`, tested tree `df60eac7`) — **all six jobs executed and
  succeeded**: changes `141464897656`, frontend `141464947477`,
  tauri-check `141464947476`, package `141464947531`, backend 3.12
  `141464947444` (4015p/10s/0f, 2995.68s), backend 3.14
  `141464947422` (4015p/10s/0f, 2545.32s); each 4025 collected, zero
  errors/teardown errors. Package CI success is not installer
  qualification or release readiness.
- Evidence classes kept distinct: immutable local regression,
  provisional combined CI, fresh integrated-head CI, fresh
  merged-main CI — no double-counted coverage.

## 21. Merged-main verification

Merged-main `5854e021` verified: parents exact, tree `df60eac7`
byte-identical to authorized integration tree, diff boundary exact,
all four installation commits + integration commit + complete RR
ancestry present, main-side content byte-identical to `20094751`,
migration `0030_u4`, ruleset `26991619`, contracts and fingerprints
intact, all non-activation declarations preserved.

## 22. Regression coverage and case preservation

Case progression (all collected, permanent):

| Stage | Δ | Cumulative |
|---|---|---|
| Initial implementation | +111 | 111 |
| First bounded correction | +42 | 153 |
| N1/N2/N3 hardening | +7 | 160 |
| R7-BR correction | +6 | 166 |
| Controlled integration | +0 | 166 |
| Final implementation merge | +0 | 166 |

Verified on the accepted tree: installation suite
`backend/tests/test_runtime_installation_u5d0b3b3.py` — 166/166;
acquisition suite `backend/tests/test_runtime_acquisition_u5d0b3b2.py`
— 194/194; combined focused batch (installation + acquisition +
`test_m11.py` + `test_commit_evidence_u5c1b.py` +
`test_pipelineplan_u5c2b.py`) — 596/596. RR-01 permanent regression +
B1–B5 strengthened objectives, real Windows filesystem coverage,
actual cross-process lock coverage, Probe A/B/C, R7-BR RB1–RB6 — all
green. No new skips, removals, weakened assertions or artificial
coverage; platform-specific skip dispositions preserved.

## 23. Protected regression baseline accounting

| Step | Δ | Baseline |
|---|---|---|
| Original protected baseline | — | 1308 |
| β3-B3.2 acquisition contribution | +194 | 1502 |
| RR-01 permanent regression | +1 | **1503 (effective)** |
| RR-02 corrections | +0 collected | 1503 |
| β3-B3.3 installation contribution | +166 | — |
| **Proposed post-closure baseline** | | **1669** |

Merged-main backend collection 4025; acquisition 194; installation
166. The entire accepted installation suite is proposed for permanent
protected regression status. Conditional promotion approved in
principle — **effective only after this consolidated closeout PR is
separately authorized, merged and merged-main verified**; until then
the effective baseline remains 1503. The protected baseline is a
documented acceptance policy, not an automatically enforced
executable regression manifest; no G3-style enforcement implemented.

## 24. Contract and migration preservation

`rref:v0`, `racq:v0`, `rgen:v0`, `rtq:v1`, `lcfg:v1`, `hwid:nv/v1`,
`execbind:v1`, `identity_cached()`, `evidence_cached()`, all ten
fingerprints, canonical reference/acquisition/generation identities,
migration `0030_u4`, synthetic namespace, publication and
reconciliation semantics, backup admission and cancellation
semantics, background monitor semantics — preserved. No new contract
or migration introduced.

## 25. Synthetic publication and non-activation boundaries

All five declarations preserved:

`production_trust: false` · `execution_eligible: false` ·
`operational_qualification: "unestablished"` ·
`trusted_enrollment: "unestablished"` ·
`installation_publication: "not_performed"`.

Synthetic publication is not production installation publication;
installation generation identity does not establish trusted
enrollment, execution eligibility or operational qualification. No
real runtime acquisition, execution, provider integration or
production activation was performed or claimed.

## 26. Accepted technical limitations

- Windows-first publication; POSIX publication unsupported.
- Residual concurrent filesystem modification and replacement risks.
- No universal adversarial filesystem tamper resistance.
- No comprehensive process-wide memory guarantee.
- No comprehensive production storage quota guarantee.
- No universal power-loss durability guarantee.
- Observational reconciliation — no automatic adoption or repair.
- No active-generation selection implementation.
- No production installation registry or migration.
- No production runtime execution authorization.
- Local Python 3.12 execution not established.
- Seven inherited Ruff violations in `test_m11.py` (unchanged on
  accepted main).
- Finite reliability-test synchronization timeouts.
- B4 historical scheduling interleaving not reconstructed.
- B5 was preventive hardening — never observed failing.

## 27. Deferred V4 requirements — β3-B3.4 handoff

Preserved and assigned to the β3-B3.4 architecture assessment and
controlled integration verification track:

- Authority authenticity remains unestablished.
- Permit and operation authorization continuity remain
  unestablished.
- Genuine acquisition provenance remains unestablished.
- A fabricated but structurally consistent acquisition envelope
  remains constructible.
- Canonical digest consistency does not establish authenticity.

The future assessment must address genuine acquisition-to-
installation continuity, association with the actual supplied
authority, permit/operation authorization and revocation continuity,
distinguishing genuine evidence from fabricated consistent envelopes,
protected-contract and isolation preservation, verification and
regression requirements, and owner-approved scope decisions. V4 is
not implemented here; β3-B3.4 architecture is not predetermined; no
production enrollment, publication or execution is authorized.

## 28. Governance and evidence preservation

- Ruleset `26991619` active and unchanged; required checks honored;
  no administrator bypass; no settings changes; no history rewriting.
- All retained branches preserved (installation branch at `1181a4c3`).
- All 14 evidence artifacts preserved.
- All historical successful and failed CI evidence preserved,
  including failed run `46213955568`/job `141193702752`.
- Outstanding G1–G4 governance obligations unchanged.
- `AGENTS.md` unchanged; canonical roadmap structure preserved;
  no executable protected-baseline enforcement implemented; no
  evidence or branch deleted.

## 29. Subsequent phase handoff requirements

- Consolidated documentation PR: separately authorized exact-head
  merge + merged-main verification required (§30).
- Effective baseline promotion 1503→1669: separately authorized,
  conditional on that verification.
- β3-B3.4: separate architecture authorization required (§27).
- All other holds unchanged: β3-B4, β3-C, β3-D, β3-E, M4.1, C4
  (all 47 checks), C5, DeepSeek B2b live validation, G1–G4, real
  provider calls, API expenditure, real runtime acquisition,
  production installation publication, AI runtime execution,
  trusted enrollment, production activation.

## 30. Closure effectiveness and owner approval gates

The following become effective **only after a separately authorized
exact-head documentation merge and successful merged-main
verification**:

- RR-02 formal documentation closure.
- β3-B3.3 formal milestone closure.
- Effective protected regression baseline promotion 1503 → 1669.

Until then: RR-01 remains formally closed; RR-02 remains technically
complete and merged-main verified; β3-B3.3 remains technically
accepted and merged-main verified; the effective protected baseline
remains 1503; the proposed baseline remains 1669. This document does
not itself declare formal closure.
