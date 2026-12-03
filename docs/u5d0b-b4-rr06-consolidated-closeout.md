# U-5d-0b β3-B4 and RR-06 consolidated formal closure record

Status of this document: consolidated closure documentation prepared under separate owner authorization. Consolidated formal closure becomes **effective only** after separate owner acceptance, an authorized exact-head documentation merge, and fresh merged-main verification. Until then it is a prepared record, not an effective closure.

Authoritative evidence inventory: `backend/governance-evidence/r1-r5-closeout-reconciliation.json` (complete SHA-256 identities, sizes and paths for all R1–R5 artifacts). Gate 0A checkpoint: `backend/governance-evidence/gate0a-b4rr06-closeout.json` (SHA-256 `3e3234b20c9234f07911e203cd8d2c247709ad813583aceff1a8916f257cf3ef`, 2,691 bytes).

## 1. Executive closure summary

β3-B4 delivered the explicit synthetic reference-to-generation enrollment milestone (`renroll:v0`) across three authorized stages:

- **B4-I** — synthetic enrollment foundation: canonical subject, permit custody, append-only event ledger, create-only publication, deterministic replay, bounded enumeration, non-mutating observation, fail-closed behavior. Merged `8e7fbde5` (PR #212), merged-main CI `46883536933` all six jobs green.
- **B4-II** — enrollment lifecycle: `revoke_enrollment`, `invalidate_enrollment`, `supersede_enrollment`, same-authority lifecycle restrictions, historical exact-retry semantics, terminal-withdrawal capacity reservation, atomic supersession, authority-revocation observation, reconciliation. Merged `59007da9` (PR #213), merged-main CI `47002625467` all six jobs green.
- **B4-III** — governance evolution: exact protected-membership admission of the 227-node enrollment inventory, disposition-policy evolution to six conditional local exceptions, executable four-file governance implementation, controlled RR-06 integration, final acceptance and merge. Merged `02432a3` (PR #214), merged-main CI `47184310267` all six jobs green.

**RR-06** was a regression-reliability intervention inside B4: investigation (RR-06-A) of the original l91 forced-termination failure under Alternative B, a test-only synchronization correction (RR-06-B) merged `81643f9` (PR #215), and resolution of the x10 evidence-storage blocker via an authorized inert-name custody amendment. No production source was modified by RR-06.

All stages are **technically complete and merged on accepted main**. This document consolidates the formal closure record. It does not authorize activation of any kind.

## 2. Scope and non-goals

In scope: the synthetic enrollment contract `renroll:v0` (`backend/app/domain/runtime_enrollment.py`), its 227-node permanent regression inventory (`backend/tests/test_runtime_enrollment_u5d0b4.py`), the governance evolution that admitted that inventory to mechanically enforced protected membership, and the RR-06 reliability correction. Out of scope: actual trusted enrollment, operational qualification, execution eligibility, production trust, any authenticated or durable authority registry, any live provider call, any production importer or activation path. Those remain separately held (β3-C/β3-D/β3-E, G1-R1).

## 3. Accepted technical checkpoint

- Accepted main: `02432a3bead4e7f2faa490e7626233d6b46eaaee`
- Tree: `9635236ff032354c4b9d4eb40bdb63c1e895546f`
- Ordered merge parents: `81643f9d1998625b6d8b8d58ec8a82bbc2fdbb29` (first), `bd955ae4939bfcaf282072f73df866687b6612ca` (second)
- PR #214 merged: 2026-12-03T19:22:36Z
- Accepted merged-main CI: `47184310267`, attempt 1 — all six required contexts actually executed and succeeded (changes, frontend, tauri-check, package, backend 3.12, backend 3.14)
- Backend collection: **4,438**; enrollment inventory: **227**; protected membership: **1,997** across **20** files; governance infrastructure: **85**; approved conditional local dispositions: **6**; migration head: `0030_u4`
- Membership SHA-256: `80bedbabcb680a4c66d3ec281c197ba10bd808715eaaac288124070d69320db5`
- Policy SHA-256: `d3b7d962e2e57be3fcbb534754a7463342e19a6de54fa8b05ceb6e91b357509b`

## 4. Complete B4 milestone chronology

| Date (UTC) | Event | Identity |
|---|---|---|
| 2026-12-01 | B4-I implementation branch work: `174b805` foundation → `60a6ddc` H1–H7 acceptance-hardening → `eccf30f` J2 observational filesystem safety → `1dd8d9d` accepted-main integration | branch `feat/u5d0b-b4i-synthetic-enrollment` |
| 2026-12-02 | B4-I merged via PR #212 | merge `8e7fbde5`, CI `46883536933` |
| 2026-12-02–03 | B4-II implementation: `2b0e3c2` lifecycle → `0601b94` F1/F5/F7 bounded corrections → `4868383` J2/J3/J4-a coverage + physical directory bound | branch `feat/u5d0b-b4ii-enrollment-lifecycle` |
| 2026-12-03 | B4-II merged via PR #213 | merge `59007da9`, CI `47002625467` |
| 2026-12-03 | B4-III-A exact proposal: nine artifacts `b4iiia-01`…`b4iiia-09` produced under `backend/governance-evidence/`; owner ratification of 1,997 membership + six-disposition policy | digests `80bedbab…` / `d3b7d962…` |
| 2026-12-03 | B4-III-B governance implementation, original candidate `a533e1f` (tree `8f1bf059…`); original local regression **failed**; unauthorized supplementary second regression executed (qualified historical limitation); RR-06 interruption for the l91 failure | PR #214 opened draft |
| 2026-12-03 | RR-06-A investigation (Alternative B); x10 evidence-storage blocker; authorized custody amendment `probe-rr06a.py` → `probe-rr06a.py.txt` | custody dirs `rr06a-probes/`, `rr06b-custody-amendment/`, `rr06b-blocker-x10/` |
| 2026-12-03 | RR-06-B correction commit `b8bf180` merged via PR #215 | merge `81643f9`, CI `47138868843` |
| 2026-12-03 | Controlled integration `git merge --no-ff 81643f9` → integrated candidate `bd955ae` (tree `9635236f`); local canonical regression 4,421/17 exit 0; fresh exact-head PR CI `47163356900` | Gate 0A `e84ccba0…` |
| 2026-12-03 | III-C: L1–L5 reconciliation, ready transition, exact-head guarded merge of PR #214 | merge `02432a3`, CI `47184310267` |

Distinguishing chronology classes: original decisions were made at each stage's implementation time; corrections were separately authorized bounded interventions; reconstructed history is limited to what retained canonical evidence supports; owner ratification occurred at the documented gate boundaries (III-A proposal ratification, RR-06 technical completion ratification, III-C final acceptance).

## 5. Architecture alternatives and decisions

The accepted architecture is the **staged hybrid**: a synthetic enrollment ledger mediates between the isolated synthetic contracts (`rref:v0` reference, `rgen:v0` generation/installation) and a future actual authority/registry, with each stage independently verifiable under the existing two-tier governance model. Alternatives — immediate production authority, in-place ledger reuse of the installation namespace, or deferring enrollment to the actual-qualification stage — were not selected because they conflate synthetic and production trust, break namespace isolation, or leave the enrollment contract unexercised until the highest-risk stage.

## 6. Synthetic enrollment foundation

`renroll:v0` (`backend/app/domain/runtime_enrollment.py`, blob `e6c291e5f30c2e5176964eb9ace251bce82e6669`, blob-content SHA-256 `abe9cc53f92b28fcc26f45c32b43d74b949cc2e95a6c6bf9ad931306b266ecf4`, 102,145 bytes) implements an isolated synthetic enrollment contract. `AUTHORITY_CLASS` is the literal `"synthetic_enrollment"`; authority labels produce `authority_digest()` values that carry no authentication, no credentials, and no durable cross-run registry. The ledger lives under the `runtime-enroll` namespace, `events` subdirectory, in a caller-designated enrollment root. No production importer references the module; source-isolation tests enforce that invariant.

## 7. Enrollment lifecycle operations

Operations: `enroll`, `revoke_enrollment`, `invalidate_enrollment`, `supersede_enrollment`, plus non-mutating `verify_enrollment` and `reconcile_enrollments`. Event types: `enroll`, `revoke`, `invalidate`, `supersede`. Instance dispositions: `enrolled`, `superseded`, `revoked`, `invalidated`. Terminal operations are `revoke` and `invalidate`; `supersede` is an atomic termination-plus-creation under the same reference and same authority.

## 8. Authority and permit model

Every mutation requires an explicit permit: `policy` → `permit` → operation. `permit_digest()` binds the permit canonically; single-use semantics are enforced through the folded `permits_used` replay state — a permit digest may authorize at most one committed event. `default_policy()` produces the synthetic default; `_valid_policy`/`_valid_permit` enforce bounded structure (`_MAX_POLICY_BYTES` 64 KiB, `_MAX_PERMIT_BYTES` 8 KiB). Caller-supplied reason metadata (`withdrawal`, `supersession`, `evidence_loss`, `policy_change`, `other`, ≤256 chars) is descriptive only — the permit binds authorized scope, never reason text. Authority snapshots expose `permits()`, `is_revoked_reference/permit/authority()` membership tests bounded by `_MAX_PERMITS` 256 and `_MAX_REVOKED` 512.

## 9. Ledger and replay model

The ledger is append-only: each committed event is one create-only file `ev-{seq:08d}-{event_id tail}.json` under `runtime-enroll/events/`. `_fold()` deterministically replays the directory: global sequence order, per-subject predecessor validation, exact event-identity recomputation (`event_digest`), duplicate and replay rejection, lifecycle-target validity (`ledger_lifecycle_target_absent/_terminal/_authority_mismatch/_reference_mismatch/_superseding_invalid/_terminated_mismatch/_effective_conflict`), foreign/orphan/malformed tracking. Fold state carries `events`, `instances`, `permits_used`, `effective`, `subjects`, `subject_counts`, `seq_max`, `bytes_used`, `entries_scanned`, `foreign`, `orphans`, `malformed`, and the `reservation` block. An empty ledger is valid; an unsafe or reparse-point events directory fails closed (`events_dir_unsafe`/`events_dir_reparse`).

## 10. Publication and cancellation semantics

`_commit_event` performs single authoritative create-only publication: exclusive temporary `ev-{seq}-{tail}.{nonce}.tmp` (`"xb"`), buffered write, `flush` + `fsync`, `os.link` to the final name, then post-link `fstat` identity and byte compare. Outcomes: `committed`, `collision` (`tmp_exists`/`event_exists`), `unconfirmed` (genuine write/link failures or confirmation divergence). Cancellation is checked via `cancel_check` through the pipeline: cancellation before publication may cancel the operation; **cancellation alone after successful publication never converts a committed outcome into uncertainty** — only a genuine confirmation failure reports `unconfirmed`. Temporary-object custody is preserved: temporaries are removed on classified failure paths but their existence is accounted in directory-entry bounds.

## 11. Filesystem and concurrency guarantees

Windows-first filesystem model: `_canonical_root` root canonicalization, `_platform_supported`/`_local_drive`/`_volume_fs_name`/`_fs_supported` local-NTFS gating, `_reparse`/`_ancestor_reparse`/`_reparse_stat` reparse-point and ancestor inspection, dangling junction and symlink/reparse refusal, `_inspect_fs_object` lock-file inspection, `_observe_namespace` bounded namespace observation, pre-open and post-open identity checks, bounded reads and bounded incremental directory enumeration (abort at `_MAX_DIR_ENTRIES` rather than materializing an unbounded listing). Concurrency: in-process per-subject serialization (`_subject_lock`), cross-process OS locking through the root lock file (`_root_lock_acquire`/`_root_lock_release`), `_mutation_gate` admission, actual child-process contention verification (l91 class), pairwise lifecycle-operation verification, legal serial outcomes only. Directory `fsync` best-effort (`_fsync_dir`). Preserved limitation: check-to-open and external filesystem mutation races are not universally eliminated; no hostile-administrator resistance; no universal cross-platform guarantee.

## 12. Capacity and reservation model

Bounded ledger model (verified against source): global event limit `_MAX_EVENTS` = **4096**; aggregate replay byte limit `_MAX_REPLAY_BYTES` = **32 MiB**; per-event byte limit `_MAX_EVENT_BYTES` = **64 KiB**; per-subject event limit `_MAX_SUBJECT_EVENTS` = **64**; directory-entry limit `_MAX_DIR_ENTRIES` = **8192**; metadata bounds `_MAX_META_NODES` 65536, `_MAX_META_DEPTH` 48, `_MAX_META_STRING` 1 MiB, scalar/container representation costs 32/16; `_MAX_GEN_META` 64 KiB, `_MAX_REFUSALS` 64 × 160 chars, `_FOLD_CHECKPOINT` 256, `_EVIDENCE_PAIRS` 64. **Terminal-withdrawal reservation** (DEC06): each effective instance reserves one hard-ceiling-sized event slot plus `_RESERVE_EVENT_BYTES` (64 KiB) so an authorized terminal withdrawal is not crowded out by later effective-instance creation — *logical ledger capacity only, not filesystem space*. `_capacity_check` enforces projected post-operation accounting: every publication requires `entries_scanned + 2 ≤ _MAX_DIR_ENTRIES` (J4-a: temporary and authoritative entries coexist, retained temporary on genuine failure); effective-creating legs must keep the reservation intact (`ledger_reserved_capacity`, `ledger_subject_reserved_capacity`); same-subject supersession nets zero effective growth (the old obligation transfers); cross-subject supersession charges the old subject's event count; terminal withdrawals are exempt from the reservation invariant (they consume their own reservation) and only hard ceilings apply; `count_deficit`/`bytes_deficit` report legacy reservation deficits in fold state. Reservation protects capacity under the stated model — it is **not** an unconditional guarantee that withdrawal always succeeds under every filesystem, disk-space, process-failure or external-mutation condition. No pruning or recovery mechanism was authorized.

## 13. Observation and reconciliation semantics

`verify_enrollment` performs non-mutating read-only verification of the ledger and optionally a single instance; `reconcile_enrollments` performs non-mutating reconciliation with optional associated authority-context observation (`_auth_obs`), reporting aggregate and per-item dispositions including mixed aggregate eligibility, ledger-busy uncertainty, foreign/orphan/malformed counts, and reservation state. Observation never mutates ledger state; authority revocation is observed as context, not applied as a retroactive ledger rewrite.

## 14. Enrollment disposition and eligibility distinction

A committed `enrolled` event is a *historical event-validity* fact; *current eligibility* (still effective) is the fold-derived disposition at observation time. Revocation/invalidation/supersession change current disposition without erasing history. Neither historical validity nor current effectiveness establishes operational qualification or execution eligibility — those envelopes remain `unestablished`/`false` (§23).

## 15. Protected membership evolution

Previous membership 1,770 nodes across 19 files; exact admission set = the complete 227-node enrollment inventory; resulting membership **1,997 across 20 files**; zero removals, zero unauthorized renames, zero duplicates; exact set equality with the ratified III-A proposal (l46 retained as the ratified committed variant `test_l46_cancel_during_confirmation_committed`; l91 the corrected node `test_l91_forced_termination_during_publication`). Mechanically enforced via `protected-manifest/v1` `membership_sha256` `80bedbab…`.

## 16. Disposition-policy evolution

Previous policy: three approved conditional local skips. Ratified policy `disposition-policy/v2` digest `d3b7d962…`: default disposition **pass**; exactly **six** approved conditional local skips, all environment `local-windows-py3.14`, disposition `skipped`; no CI exception, no wildcard, no failure/xfail/xpass exception.

## 17. Governance tier distinction

Tier 1: the mechanically enforced membership + policy (1,997 nodes / 20 files, six dispositions) — unauthorized change fails `MEMBERSHIP_DIGEST_MISMATCH`/`POLICY_DIGEST_MISMATCH`. Tier 2: the 85 governance infrastructure tests (70 in `test_governance_verifier.py`, 15 in `test_governance_reporter.py`) plus `backend/governance/verify.py`, `reporter.py`, `evidence_schema.py`, manifest/policy files, CI enforcement, path classifier — covered by PR change-inventory and required checks with procedural owner review; **no independently anchored Tier-2 manifest**. The tiers are not conflated; the owner-gated 13-step evolution procedure is preserved (§21).

## 18. RR-06 investigation and correction

RR-06-A: the original l91 failure (`test_l91_forced_termination_during_publication` intermittently observing the ledger lock still held after forced child-process termination) was investigated under **Alternative B** — controlled diagnostic observation of the post-kill lock-release path. Demonstrated mechanism: OS lock release after process teardown is observable but not instantaneous; the original test's immediate observation could race it. **Qualification:** the mechanism was demonstrated; conclusive proof of the historical failing execution's internal timing was not established (small-sample, observed-platform-bounded). No production defect was demonstrated. RR-06-B: test-only correction `b8bf180` — bounded synchronization with monotonic deadline, definitive observation requirement, and mandatory revoked-disposition assertions; original l91 node identity preserved; no production source modified (enrollment test blob `e84c58cdaf5c45c502d8287376d972113ceb413b`, blob-content SHA-256 `f7cb3d12bd080755c7a601e344208dea3d8030405036df14af221e96f2d75da1`, 180,173 bytes). Merged `81643f9` (PR #215), merged-main CI `47138868843` all six green. Bounded process-cleanup qualification preserved: cleanup of the forced-killed child's process tree is verified within the observed scope, not guaranteed universally.

## 19. Verification and evidence custody

Permanent custody under `backend/governance-evidence/`: B4-I/B4-II execution evidence (`evidence-local-0601b94.jsonl`, `evidence-local-4868383.jsonl`, `evidence-local-h7.jsonl`, `evidence-local-final.jsonl`, `console-local-*.log`, `canonical-vectors-0601b94.json`, `ci-artifacts-0601b94/`, `ci-artifacts-4868383/`, `ci-artifacts-59007da-merged-main/`); nine III-A proposal artifacts (`b4iiia-01`…`b4iiia-09`); original III-B evidence (`local-regression-a533e1f/`, `local-regression-a533e1f-attempt2/`, `ci-artifacts-a533e1f-pr214/`); RR-06 evidence (`rr06a-probes/`, `rr06b-blocker-x10/`, `rr06b-custody-amendment/`, `local-regression-b8bf180/`, `ci-artifacts-b8bf180-pr215/`, `ci-artifacts-merged-main-81643f9/`); controlled-integration evidence (`local-regression-bd955ae/`, `ci-artifacts-bd955ae-pr214/`); merged-main evidence (`ci-artifacts-merged-main-02432a3/`, custody manifest `320eaf4a…`); Gate 0A checkpoints (`gate0a-b4iii-checkpoint.json`, `gate0a-b4iii-integration.json` `e84ccba0…`, `gate0a-j-reconciliation.json`, `gate0a-rr06b-checkpoint.json`, `gate0a-b4rr06-closeout.json`). Complete identities in `r1-r5-closeout-reconciliation.json`. Verification-result association: the result schema records dispositions/mode/observations/result/session_exitstatus only — identical bytes across legs arise from identical dispositions (PR legs `85d1b5e3…`, merged-main legs `85d1b5e3…`, RR-06 legs `8bcf4d4b…`); a verify-result file alone does not establish execution identity (P9).

## 20. Historical limitations

Carried forward without reopening: original B4-II Gate 0A artifact unavailable; original B4-II local canonical JSONL unavailable; ratified historical test adaptations (incl. l46 rename); aborted-regression partial-evidence deletion; historical overwritten diagnostic artifacts; RR-06 combined B/C/D invocation and supplementary `-rs` execution (incomplete diagnostic evidence — missing totals/canonical, exit-status masking); original verifier environment-identifier error with overwritten first output; missing exact original blocker start timestamp; RR-06 historical causation qualification; small-sample lock-release observations; transient contention-branch evidence limitation; bounded process-cleanup qualification; RR-05 timing uncertainty; incomplete historical timestamp evidence; abbreviated historical reporting; recorded-local chronology vs authenticated chronology. Missing original artifacts are not reconstructed.

## 21. Permanent verification procedures

**P1** actual process exit-status integrity — every execution's real exit status captured; no pipeline masking. **P2** create-only evidence — unique dirs; no overwrite/deletion to reuse paths. **P3** unique execution identity allocated before invocation. **P4** inert diagnostic source convention inside scanned evidence directories (the `.py.txt` amendment). **P5** complete in-invocation reporting incl. skip reasons (`-rs` inside the single authorized run). **P6** authorization discipline — no unauthorized supplementary execution. **P7** explicit classification of successful canonical, failed, and incomplete diagnostic evidence. **P8** complete evidence identities — authoritative inventories retain complete hashes, exact paths, sizes and metadata; narrative may abbreviate only with a clear authoritative reference (this document → `r1-r5-closeout-reconciliation.json`). **P9** explicit artifact association — verify-result files remain bound to canonical artifact, invocation expectations, env/commit/tree/run/attempt and actual exit status; identical result bytes are not independent execution identity. **P10** historical baseline isolation — newly discovered evidence is separately inventoried, never silently folded into ratified fingerprint sets (the `g3f245` file is inventoried in R5, outside the 14-artifact set). P1–P7 were applied successfully during controlled integration and III-C; P8–P10 are documentation-only procedural additions ratified in this authorization — no new enforcement mechanism is implied.

## 22. Outstanding risks and holds

Preserved holds: β3-C synthetic qualification harness, β3-D actual qualification, β3-E final review, G1-R1 implementation, M4.1 real inference, C4 (47 human checks), C5, DeepSeek B2b live validation, RR-05 implementation, provider calls/spending, real acquisition and execution, actual trusted enrollment, production publication and activation. Maintenance qualification preserved: broad `OSError` handling in existing enrollment tests may classify rare OS-level failures as env-skips; retained as accepted technical debt. Windows long-path limitation remains tracked. Reservation/representation bounds are model bounds, not physical-resource guarantees. No administrative recovery, pruning or adoption mechanism exists or was authorized.

## 23. Non-activation guarantees

Every envelope carries and continues to carry: `production_trust: false`, `execution_eligible: false`, `operational_qualification: "unestablished"`, `trusted_enrollment: "unestablished"`, `installation_publication: "not_performed"`, `authority_class: "synthetic_enrollment"`. Synthetic authority remains synthetic; protected-membership admission does not establish actual trusted enrollment, operational qualification, execution eligibility or production trust. Formal documentation closure does not authorize activation.

## 24. Future qualification boundary

Progress beyond this record requires the held stages in order: β3-C (synthetic qualification harness), β3-D (actual qualification), β3-E (final review), plus G1-R1 (attributable identity and least-privilege enforcement) before any actual trusted enrollment or activation path. None is implied or advanced by this closure.

## 25. Formal closure acceptance criteria

Consolidated formal closure becomes effective only upon separate owner authorization completing: (1) documentation acceptance, (2) exact-head guarded merge of the documentation PR, (3) fresh merged-main verification, (4) accepted checkpoint promotion if the merge advances main, (5) effective consolidated formal closure declaration. This document prepared under the documentation authorization satisfies the content criteria; the procedural criteria remain open.

---

# Consolidated technical record

## A. B4 architecture decision record

The staged hybrid architecture records: synthetic enrollment ledger as the single mediation point; explicit enrollment operation (never implicit side-effect); application-wide machine-context scope for the enrollment root; distinct identities — *reference* (rref digest), *generation* (rgen identity), *enrollment instance* (`instance_digest(subject_digest, permit_digest)`), *event* (`event_digest`, sequence, `event_id`), *attempt* (per-invocation operation/nonce); stable subject identity (`subject_digest`) independent of any single event; canonical policy identity (`policy_digest`) and permit identity (`permit_digest`); exact operation-subject binding through the permit; single-use permit semantics via `permits_used` replay; historical exact-retry semantics (`_retry_check` recognizes an already-committed identical event and reports the historical disposition); same-authority lifecycle restrictions (`ledger_lifecycle_authority_mismatch`); deferred actual authority and registry design behind G1-R1; synthetic authority is never represented as authenticated production authority. Rationale for the staged hybrid is recorded in §5.

## B. Seven distinct trust properties

1. **Runtime reference validity** — established synthetically by `rref:v0` (prior milestone).
2. **Acquisition verification** — established synthetically by `racq:v0` (prior milestone).
3. **Installation integrity** — established synthetically by `rgen:v0` (prior milestone).
4. **Enrollment** — established synthetically by `renroll:v0` (this milestone): a canonical, replayable, fail-closed record of explicit synthetic enrollments with lifecycle operations.
5. **Operational qualification** — **unestablished** (β3-C/β3-D scope).
6. **Execution eligibility** — **unestablished**; `execution_eligible: false` on every envelope.
7. **Production trust** — **unestablished**; no authenticated authority, no durable registry, `production_trust: false`.

A successful synthetic enrollment establishes property 4 within synthetic scope only. It implies nothing about 5–7.

## C. B4-I enrollment foundation

Accepted foundation: `renroll:v0` contract; canonical enrollment subject (reference digest + generation identity + subject metadata); explicit permit custody (permit passed to each operation, never ambient); generation revalidation (`_verify_generation`); synthetic authority association (`authority_class: "synthetic_enrollment"`); append-only event ledger (§9); create-only publication (§10); global event sequencing (seq-ordered filenames + fold); per-subject predecessor validation; exact event identity recomputation; duplicate and replay rejection; effective-enrollment constraints (one effective instance per reference digest, `ledger_effective_conflict`); bounded metadata and filesystem enumeration (§12); non-mutating observation (`verify_enrollment`); fail-closed refusals (`_refusal`/`_failed`/`_cancelled` envelopes). Accepted corrections delivered over the original delivery: H1–H9 acceptance-hardening (commits through `60a6ddc` plus subsequent items) and J2 observational filesystem-safety hardening (`eccf30f`) — original delivery and its corrections are distinguished, not folded.

## D. Filesystem and reparse-point hardening

Documented model (§11): actual Windows NTFS verification (`_platform_supported`, `_local_drive`, `_volume_fs_name`, `_fs_supported`); namespace inspection (`_observe_namespace`); ancestor inspection (`_ancestor_reparse`); dangling-junction refusal; symlink and reparse-point refusal (`_reparse`, `_reparse_stat`); lock-file inspection (`_inspect_fs_object` on the lock path); pre-open and post-open identity checks (post-link `fstat` + byte compare); bounded reads (`_read_bounded_json`); bounded directory enumeration (incremental abort at 8192); actual cross-process lock verification (root lock file + child-process contention tests). Limitations preserved verbatim: check-to-open and external-mutation races not universally eliminated; no hostile-administrator resistance; no universal cross-platform guarantee; Windows long-path limitation tracked.

## E. B4-II lifecycle operations

`revoke_enrollment`, `invalidate_enrollment` (terminal withdrawals), `supersede_enrollment` (atomic same-reference same-authority termination + new effective instance). Exact historical retry behavior: `_retry_check` — identical committed event → historical disposition reported, not a second event. Current-disposition reporting on every operation envelope. Same-reference and same-authority supersession enforced at replay (`ledger_lifecycle_reference_mismatch`, `ledger_lifecycle_authority_mismatch`). Atomic supersession event semantics: single event both terminates the old instance and creates the new effective instance (`terminated_event_id` provenance binding, `superseding_instance_id` basis binding). Authority-revocation observation through `is_revoked_*` snapshot tests and `_auth_obs`. Terminal withdrawal semantics: post-terminal lifecycle ops refuse `ledger_lifecycle_terminal`. Optional associated authority context on observation; malformed or unrelated context fails closed. Ratified decisions DEC01–DEC07 (incl. DEC06 terminal-withdrawal reservation) and lifecycle decisions S1–S12 are recorded in the stage evidence; detailed per-item enumeration is retained in the authorized stage reports — this record asserts the verified mechanism set, not invented per-item restatement. Historical event validity vs current eligibility per §14. Revocation does not establish a durable production authority registry.

## F. Capacity and reservation model

See §12 for the verified constants and the complete accounting rules: global/aggregate/per-event/per-subject/directory-entry/metadata limits, effective-enrollment reservation, projected post-operation accounting, same-subject vs cross-subject supersession accounting, temporary+final coexistence, retained-temporary accounting, terminal-withdrawal hard-limit behavior, and legacy reservation deficits (`count_deficit`/`bytes_deficit`). Qualification preserved: reservation protects capacity under the model; it is not an unconditional physical-resource guarantee; no pruning/recovery mechanism authorized.

## G. Publication and cancellation semantics

See §10. Accepted distinction maintained: pre-publication cancellation may cancel the operation; physical publication is the `os.link`; post-publication confirmation is the `fstat` + byte-compare leg; committed outcome cannot be un-committed by cancellation alone; uncertain outcome requires genuine confirmation divergence; historical exact retry replays the committed disposition; current observed disposition is reported per invocation. Temporary-object custody preserved. No universal crash or power-loss durability is claimed.

## H. Concurrency and observation

In-process per-subject serialization; cross-process OS root lock; actual child-process contention verification (l91-class tests, corrected per RR-06-B); legal serial outcomes only (one operation wins the lock; losers observe ledger-busy/lock-held uncertainty, never interleaved partial commits); pairwise lifecycle-operation verification; non-mutating verify/reconcile; associated authority-context observation; mixed aggregate eligibility reporting; historical vs current disposition separation; ledger-busy uncertainty as a first-class outcome. Bounded scope: verified on actual Windows NTFS under the test matrix — not extrapolated to every filesystem, process tree or hostile concurrency condition.

## I. B4-II correction history

Original implementation `2b0e3c2`; F1–F14 correction cycle (bounded corrections delivered through `0601b94` — "F1/F5/F7" in the commit subject — and subsequent authorized corrections covering capacity accounting F4/F5, retry disposition, cancellation semantics, same-subject reservation, reconciliation authority-context); J1–J7 hardening (delivered through `4868383` — J2/J3/J4-a per commit subject: enroll-supersede coverage, reconcile authority observation, physical directory bound); K1–K5 final reconciliation; accepted l46 identity correction (ratified committed variant). Inventory evolution 130→181→219→227 enrollment nodes across the correction cycles, final 227 at merge. Commits/trees recorded in §4; stage evidence retained under `backend/governance-evidence/` (§19). Superseded behavior and historical limitations are preserved, not silently erased; per-item F/J/K enumeration is retained in the authorized stage reports.

## J. B4-III-A exact proposal

Previous protected membership 1,770 / 19 files; exact admission set 227 enrollment nodes; proposed and ratified membership 1,997 / 20 files; zero unauthorized removals or renames; exact set equality; nine retained proposal artifacts `b4iiia-01-accepted-membership.json` … `b4iiia-09-proposal-summary.json`; ratified digests `80bedbab…`/`d3b7d962…`; owner ratification boundary explicit. The proposal, the implementation candidate and the subsequently effective main baseline are three distinct artifacts: the earlier 1,770-node baseline never contained the 227 enrollment nodes.

## K. B4-III-B governance implementation

Exact four-file implementation boundary: `backend/governance/protected_manifest.json` (blob `2f5c2268c00128cc25ba86bf92401d1456305c2f`, 172,408 B), `backend/governance/disposition_policy.json` (`e1ca49d441f2bafe04dc776acef261b59609d6ac`, 4,651 B), `backend/governance/evidence_schema.py` (`3841401a48405b34e8db24daa7ee6d64e2158012`, 12,705 B), `backend/tests/test_governance_verifier.py` (`51566b4caba359b8dede3699f0232116680e4074`, 64,209 B) — blob-content SHA-256s `cb80946b…`/`f9f52858…`/`074b8acd…`/`97c1d9a5…` (complete values in R1 inventory). Original candidate `a533e1f` (tree `8f1bf059…`); ratified anchor evolution (membership/policy digest fields + numeric baselines + 20-file path-hash inventory); original 83 governance identities preserved; exactly two authorized additions; final 85-node inventory. The **original local regression failed** (l91 class) and the unauthorized supplementary second regression remains a qualified historical limitation — neither is described as successful. RR-06 interrupted the stage; controlled integration produced `bd955ae`.

## L. B4-III-C final acceptance

Integrated candidate `bd955ae4939bfcaf282072f73df866687b6612ca`, tree `9635236ff032354c4b9d4eb40bdb63c1e895546f`, ordered parents `[a533e1f, 81643f9]`; L1–L5 read-only reconciliation complete; exact-head PR CI `47163356900` (tested merge `51eeb912`, tree `9635236f`); ready transition; exact-head guarded merge; actual merged main `02432a3bead4e7f2faa490e7626233d6b46eaaee`; fresh merged-main CI `47184310267` — all six required contexts executed and succeeded; exact 1,997-node membership + six-disposition policy enforced on both backend legs (4,438 collected / 4,428 passed / 10 established unprotected skips / exit 0; 1,997/1,997 protected, 227/227 enrollment, 85/85 governance, zero violations); baseline promoted to 4,438/227/1,997/20/85/6/`0030_u4`. Chronology in §4; evidence references in §19.

## M. Exact conditional local dispositions

| Node | Env | Reason |
|---|---|---|
| `tests/test_execbind_u5d0.py::test_symlink_escape_refused` | local-windows-py3.14 | `env.symlinks-not-permitted` |
| `tests/test_execbind_u5d0.py::test_gate_containment_escape_refuses` | local-windows-py3.14 | `env.symlinks-not-permitted` |
| `tests/test_runtime_integrity_u5d0b.py::test_reparse_point_refused` | local-windows-py3.14 | `env.symlink-privilege-unavailable` |
| `tests/test_runtime_enrollment_u5d0b4.py::test_g15_generation_reparse_refused` | local-windows-py3.14 | `env.symlink-privilege-unavailable` |
| `tests/test_runtime_enrollment_u5d0b4.py::test_x03_reparse_root_refused` | local-windows-py3.14 | `env.symlink-privilege-unavailable` |
| `tests/test_runtime_enrollment_u5d0b4.py::test_x28_lock_symlink_refused` | local-windows-py3.14 | `env.symlink-privilege-unavailable` |

Disposition `skipped`; pass remains default; no CI exception; no wildcard; no failure/xfail/xpass exception. Maintenance qualification preserved: broad `OSError` handling in the existing enrollment tests may classify rare OS failures as env-skips — accepted technical debt, no test modification.

## N. Two-tier governance model

Tier 1: exact mechanically protected membership — 1,997 identities, 20 files, membership anchor `80bedbab…`, policy anchor `d3b7d962…`, canonical evidence enforcement, the existing authorized evolution procedure (authorization → candidate discovery → exact old/new inventory → adds/removes/renames/param-identity review → exact proposed fingerprints → owner ratification → authorized manifest/policy/anchor transition → immutable local verification → exact-head CI → exact-head merge → fresh merged-main enforcement → baseline promotion). Tier 2: 85 governance infrastructure tests + verifier/reporter/schema/enforcement internals — procedural owner review + PR change-inventory; no independently anchored Tier-2 manifest. The 13-step owner-gated evolution procedure is preserved unchanged.

## O. RR-06-A investigation

Original l91 failure observed in the original B4-III-B local regression: post-forced-termination lock release raced the test's immediate observation. Historical evidence and chronology retained under `local-regression-a533e1f/` and `rr06a-probes/`; missing-synchronization hypothesis selected; Alternative B (controlled diagnostic observation) chosen; actual observations demonstrated the lock-release mechanism within a bounded sample on the actual platform. Distinction preserved: demonstrated mechanism ≠ conclusive proof of the historical execution's internal timing (historical causation qualification; small-sample qualification). Investigation scope was bounded to the l91 synchronization path; no production defect demonstrated.

## P. RR-06-B correction

Test-only correction `b8bf180455c124266e82b28e7243ea5ee7a547d2`: original l91 node identity preserved (`test_l91_forced_termination_during_publication`); actual child-process execution; actual forced termination; committed-publication objective preserved; bounded synchronization with monotonic deadline; definitive-observation requirement; mandatory revoked-disposition assertions; existing production lock-contention semantics untouched; zero production source change. Accepted file blob `e84c58cdaf5c45c502d8287376d972113ceb413b`, SHA-256 `f7cb3d12bd080755c7a601e344208dea3d8030405036df14af221e96f2d75da1`. PR #215 merged `81643f9` (ordered parents `59007da9` + `b8bf180`); fresh merged-main CI `47138868843` all six green (1,770/1,770 protected, 227 enrollment, 83 gov, zero violations). Bounded process-cleanup qualification preserved.

## Q. RR-06 evidence-storage blocker

The x10 source-isolation test (`test_x10_exact_path_consumer_registry`, filesystem `rglob("*.py")` under `backend/`) failed because retained diagnostic source `governance-evidence/rr06a-probes/probe-rr06a.py` legitimately contained the scanned `runtime_enrollment` literal while not appearing in the consumer authorization list — correct detection, not a tracked candidate defect (the file was untracked evidence; `.gitignore` cannot exempt untracked files from a filesystem scan). Authorized custody amendment renamed it in place to `probe-rr06a.py.txt` — bytes preserved exactly: SHA-256 `d58d8909d5bb401cfc79554568f4eb9853b8025fa5eb80314d0b2192c306a368`, 3,069 bytes. Source-isolation enforcement was not weakened; the inert-name convention (P4) was ratified. Original blocker evidence preserved in `rr06b-blocker-x10/`; amendment artifacts in `rr06b-custody-amendment/`.

## R. RR-06 historical procedural limitations

Recorded and ratified: combined B/C/D failed invocation (single invocation rather than separately executed matrices); unauthorized supplementary `-rs` execution (incomplete diagnostic evidence: supplementary exit-status masking, missing complete totals, missing canonical evidence); original verifier environment-identifier error (`ci-windows-py312` vs `ci-windows-py3.12`) with overwritten first output; missing exact original blocker start timestamp; historical causation qualification; small-sample lock-release observations; transient contention-branch evidence limitation; bounded process-cleanup qualification. The supplementary execution remains **incomplete diagnostic evidence** — not an independently verified successful execution; no retroactive authorization.

## S. RR-05 disposition

Original performance-test failure underwent preliminary read-only triage with predetermined diagnostics; no conclusively established historical cause; no demonstrated reproducible defect within the investigated scope. RR-05 implementation remains held — not formally closed, not implemented; no new performance test execution.

## T. Threat-model and assurance limitations

Preserved explicitly: synthetic authority is not authenticated production authority; no independently established durable authority registry; no hostile-administrator resistance; no continuous generation-custody guarantee; no universal check-to-open race elimination; no universal power-loss durability; no detection guarantee for every valid-prefix ledger replacement or trailing-event deletion; no universal cross-platform filesystem guarantee; Windows long-path limitation tracked; metadata/representation bounds are not universal process-RSS guarantees; reservation accounting is not an unconditional physical-resource guarantee; no administrative recovery, pruning or adoption mechanism; no universal process-tree cleanup guarantee. Only guarantees supported by accepted implementation and evidence are documented.

## U. G1-R1 preservation

G1-R1 remains open and is not resolved by this closure: agent identity separation, least-privilege requirement, owner authority separation, existing procedural-approval limitation, existing ruleset 26991619 configuration — unchanged; no independent reviewer lockout established; no credential or permission change. Actual trusted enrollment, actual qualification and production activation remain gated by the applicable authority and G1-R1 requirements. Protected-test admission does not advance G1-R1.

## V. Non-activation preservation

All five declarations preserved exactly (§23). Synthetic publication/enrollment remain distinct from production publication/trusted enrollment. Documentation closure authorizes no activation.

---

## W. R5 — separately inventoried evidence

`evidence/g3f245-55c3e81-local-py314/evidence-local-g3f245.jsonl` — SHA-256 `863c714d4e6c9e1a427313f656e28347c6dfe6602788bc87eb28446ace1fa4cf`, 2,573,576 bytes, mtime 2026-11-30T20:22:36 (local). Asserted: commit `55c3e81f97af6af9e0834d4f542909596f28e62d`, tree `163ca4c1…`, env `local-windows-py3.14`, source local; session complete, exitstatus 0, 12,608 lines. Byte-identical custody twin at `backend/governance-evidence/evidence-local-g3f245.jsonl`. Provenance: canonical evidence of an authorized historical local run at `55c3e81` (G3-era integration, 2026-11-30). Outside the ratified 14-artifact docs-evidence fingerprint set per P10; outside `backend/` so no source-isolation interference. Retained as-is — not deleted, renamed, relocated, modified or adopted.

## X. Historical fingerprint set

14-artifact docs-evidence fingerprints preserved and recomputed-match at this record's preparation: multiset `586785c5d8cdb830bbf7e91e049b7203b03b117bf2074d00b78cc7f7d4ee79a1`, path-bound `314212c77afd82c63d0dc55bfd15ef31f48bf802b40f2eb95620bef956167f14` (canonical convention: newline-joined digests with trailing newline; `sha256 *path` lines sorted by path). Membership of the set is unchanged.

## Y. Contract and migration preservation

`protected-manifest/v1`, `disposition-policy/v2`, `governance-evidence/v2`, `renroll:v0`, `rref:v0`, `racq:v0`, `rgen:v0`, `rtq:v1`, `lcfg:v1`, `hwid:nv/v1`, `execbind:v1`, `identity_cached()`, `evidence_cached()`, the ten established fingerprints, migration head `0030_u4` — all preserved. No contract, schema, policy or migration change is part of this record.

## Z. Retained branches and worktrees

`feat/u5d0b-b4iii-protected-membership` (`bd955ae`), `fix/u5d0b-rr06-enrollment-termination-sync`, `fix/rr02-backup-concurrency-regression-reliability` (worktree `AtomicAIStudio-rr01`), detached worktrees `pre-n1-release`/`pre-n3-release` — all retained. No destructive cleanup.
