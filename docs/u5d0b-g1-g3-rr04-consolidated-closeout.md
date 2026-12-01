# U-5d-0b G1 / G3 / RR-04 — Consolidated Formal Closure

Status: **proposed formal closure — not yet effective.** This document
consolidates the accepted technical record for the G1 repository-governance
review, the G3 executable protected-baseline enforcement program (G3-0
through G3-2, including the F2/F4/F5/F6 corrections and the H7a/H7b
micro-hardening), and the RR-04 regression-reliability correction. Formal
closure becomes effective only on owner final documentation acceptance, an
authorized exact-head documentation merge, merged-main identity and fresh
merged-main CI verification, and final checkpoint promotion (§31).

All identities below were verified against repository state and retained
evidence. Where historical detail was not recoverable, the limitation is
recorded rather than reconstructed.

## 1. Executive closure summary

- **G1** (repository protection review) — assessed and dispositioned as a
  hybrid model: the existing single-owner ruleset plus procedural owner
  authorization is the accepted governance model; all optional repository
  configuration changes remain deferred. **G1-R1** (attributable identity +
  least privilege) remains an open prerequisite, not implemented (§5).
- **G3** (executable protected-baseline enforcement) — implemented and
  verified: a ratified `protected-manifest/v1` (1770 nodes / 19 files,
  digest `f0ec242a…`), a ratified `disposition-policy/v2` (three approved
  conditional local exceptions, digest `1f2bc55c…`), a `governance-evidence/v2`
  canonical evidence schema with a development-only pytest reporter, a
  standalone verifier, and CI enforcement on both required backend legs —
  hardened so that manifest and policy verification propagate failure
  independently (H7a) and the standalone manifest command enforces the
  ratified membership anchor (H7b).
- **RR-04** (compatibility in-flight regression reliability) — a bounded
  test-only correction merged into main and controlled-integrated into G3;
  technically complete; its accepted causation and coverage qualifications
  are preserved (§13).
- Accepted-main technical checkpoint after the H7 merge:
  `e8a7e802895f78bdc3c995a8687825f8daa98434` (tree
  `4e3e5186af64cf5f3fc0eefd0b50f32e68abff67`), verified by merged-main CI
  `46655421454`. Accepted backend collection **4209**; effective protected
  membership **1770**; governance infrastructure tests **83**.

## 2. Authorization history

Each stage ran under a separate explicit owner authorization; technical
acceptance, merge, and formal closure are distinct states throughout:

1. G1/G3 consolidated readiness assessment (read-only; produced the
   original D1–D13 decision register and the G3-D hybrid recommendation).
2. G3-0 targeted reconciliation (baseline composition chain, policy
   classes, evidence inventory).
3. G3-1A/1B candidate membership discovery and evidence foundation
   (commits `8c3664ae`, `9e9c9d7`).
4. G3-1C initial enforcement ratification and implementation (commit
   `1c28a88a`).
5. G3-1C F2/F4/F5 bounded corrections + controlled RR-04 integration
   (commits `867813a`, merge `55c3e81`).
6. G3-1C F6 correction + PR #208 final acceptance and exact-head merge
   (commit `29e3df76`, merge `df7e454f`, merged-main CI `46575049628`).
7. G3-1C H7a/H7b bounded micro-hardening + PR #210 (commit `2abd808b`,
   merge `e8a7e802`, merged-main CI `46655421454`).
8. G3-2 consolidated formal closure documentation (this document —
   proposed, pending owner acceptance and conditional merge).

## 3. Accepted architecture and threat model

The accepted architecture is the **G3-D hybrid** recommended by the G1/G3
readiness assessment and adopted by owner decision:

- A mechanically enforced protected membership: an executable manifest of
  exact canonical pytest node identities with a SHA-256 membership digest,
  an owner-ratified disposition policy, canonical public-safe execution
  evidence, and CI verification on both required backend legs.
- Procedural owner authorization for what the mechanism cannot decide:
  membership and policy evolution, enforcement changes, formal closure.

Threat model (as implemented): unauthorized changes to the protected
baseline — added/removed/renamed nodes, parameter-identity changes,
disposition weakening, evidence substitution, or enforcement relaxation —
must be rejected by the mechanical layer and surfaced for owner review.
The mechanical layer does **not** authenticate owner approval; fingerprints
and manifest provenance are reviewable records, not credentials.

## 4. G1 repository governance assessment

Findings accepted at the readiness assessment:

- **Ruleset** `26991619` ("Atomic Dream Engine - Main Protection"),
  `source_type: Repository`, `enforcement: active`, targeting
  `~DEFAULT_BRANCH` only, no exclusions. Rules: `deletion`;
  `non_fast_forward`; `pull_request` (`required_approving_review_count=0`,
  `dismiss_stale=false`, `required_reviewers=[]`,
  `require_code_owner_review=false`, `require_last_push_approval=false`,
  `require_review_thread_resolution=true`,
  `require_extra_approval_for_unattributed_changes=true`, allowed methods
  merge/squash/rebase); `required_status_checks` (strict policy `false`;
  contexts `changes`, `frontend`, `tauri-check`, `package`,
  `backend (3.12)`, `backend (3.14)`, all bound to `integration_id: 15368`
  / GitHub Actions). `bypass_actors: []`;
  `current_user_can_bypass: "never"`. No signed-commit, linear-history,
  merge-queue, tag, or file-path rules.
- **Actor model**: sole collaborator `mrgwart1977` (admin). Agent
  operations use the owner's credential (`gh` authenticated as
  `mrgwart1977`); the `devin-ai-integration` account exists at `read`.
  GitHub-visible identity of agent actions is therefore the owner —
  **there is no independent reviewer or independent approval
  authentication**, and none is claimed.
- **Policy classes distinguished**: repository-enforced (ruleset),
  CI-enforced (required checks + path classifier), documented owner
  policy (baseline, authorization workflow), informal conventions
  (exact-head merge procedure), and unimplemented requirements
  (independent-reviewer enforcement does not exist and is not claimed).
- **Disposition**: required-context satisfaction under GitHub semantics is
  distinct from actual job execution — a path-skipped check may satisfy
  the required-context rule while executing nothing. Reports must never
  represent skipped contexts as executed. The ruleset is adequate for
  single-owner operation; all optional configuration changes (D1–D5
  class) remain deferred.

## 5. G1-R1 residual prerequisite — open

G1-R1 is **not implemented and not resolved**. Before any actual trusted
enrollment, operational qualification, or production activation, the
following remain mandatory prerequisites:

- Attributable agent identity distinguishable from the owner.
- Least-privilege access scoping (narrower than the current
  owner-credential model).
- Separation of agent execution authority from owner administrative
  authority.
- Procedural authorization enforcement independent of the agent.

No unauthorized action is established or alleged; G1-R1 records an
architectural gap, not a violation. No membership or policy fingerprint
authenticates owner approval.

## 6. Original D1–D13 decision register

The original register (§50 of the G1/G3 readiness assessment) proposed
decision options; recommendations were assessment inputs, and the owner
subsequently adopted the G3-D hybrid. Recovered rows are quoted verbatim
where retained; unrecoverable wording is marked rather than invented.

| ID | Subject | Options considered | Owner outcome | Implement? | Verified? |
|---|---|---|---|---|---|
| D1 | G1 repository-governance decision (wording unrecoverable — limitation) | — | deferred (G1 class) | No | — |
| D2 | G1 repository-governance decision (wording unrecoverable — limitation) | — | deferred (G1 class) | No | — |
| D3 | Bypass actors / recovery | none (current) / named bypass actor / admin-only | Keep none + documented recovery | No | Yes |
| D4 | CI context enforcement | literal jobs + fail-open (current) | Keep; protect job names | No | n/a |
| D5 | Workflow protection | required checks (current) / CODEOWNERS on `.github` | Current; CODEOWNERS if reviewer added | No | Yes |
| D6 | Protected membership identity | file-granular manifest (recommended) / node markers / count-only | File-granular manifest | Yes (G3-1) | Yes |
| D7 | Original 1308 reconstruction | R1 exact (achieved) / R3 prospective | R1 — file-set recovered exactly | n/a | n/a |
| D8 | Platform skip policy | declare per-env dispositions / global-expected-pass | Per-env declared dispositions | With G3-1 | Yes |
| D9 | Execution evidence | junit XML + governance job (recommended) / count-only | junit + job | With G3-1 | Yes |
| D10 | Semantic review | protected-diff human review + hash alert / automation-only | Hash alert + mandatory human review | With G3-1 | Yes |
| D11 | Evidence retention | structured local store + ≥90d artifacts (recommended) / logs-only | Structured store + artifacts | With G3-2 | Yes |
| D12 | Baseline evolution | owner-gated manifest update / ad hoc | Owner-gated manifest update | With G3-1 | Yes |
| D13 | Sequencing | G3-1 first, G1 optional later (recommended) / parallel / G1 first | G3-1 first | n/a | n/a |

Notes: D1–D5 were the G1 repository-configuration class — all deferred as
optional because the current ruleset is adequate for single-owner
operation. The exact historical wording of D1 and D2 was not preserved in
retained evidence; their scope (G1 configuration class, deferred) is
established by the §51 recommendation that names "all G1 config changes
(D1–D5)". D7's "Original 1308 reconstruction" decision was later
**superseded** by the node-level manifest ratified under G3-1C (§10) — the
file-granular reconstruction became the seed of an exact 1770-node
membership, not the final granularity.

## 7. Refined G3-DEC decision register

The G3 implementation refined the register into implementation-facing
decisions (G3-DEC identifiers). The register below is documented from the
accepted implementation evidence; retained history preserves the closing
entries verbatim — "…no crypto auth (DEC10); D11 owner-gated evolution
via digest constant (DEC11); D12 development-only infra, no production
import (DEC12); D13 conditional decisions remain conditional (DEC13)".
DEC-01–DEC-09 wording is reconstructed from the implemented architecture
and marked refined, not verbatim.

| ID | Refined decision (as implemented) |
|---|---|
| DEC-01 | Executable manifest over documented policy: `protected-manifest/v1` carries exact canonical node IDs, not file-granular counts (refined; supersedes D6/D7 granularity). |
| DEC-02 | a87 boundary semantics: `test_a87` semantic in-place rewrite was authorized (`DEC-02/AR1`, commit `e35bc7f`); node identity preserved; exact-path source-boundary enforced (refined). |
| DEC-03 | Disposition policy as a ratified artifact: `disposition-policy/v2` with closed dispositions and per-environment exceptions (refined; implements D8). |
| DEC-04 | Canonical public-safe evidence: `governance-evidence/v2` records carry allowlisted fields only; reason is a closed classification channel (refined; implements D9 + F2). |
| DEC-05 | Development-only reporter: pytest plugin emits create-only evidence; no production importer (refined; feeds DEC-12). |
| DEC-06 | Immutable tested identity: enforcement binds to event SHAs — `github.sha` (tested merge for PRs, pushed commit for pushes) plus PR merge-parent equality to base/head SHAs (refined; F4/F6). |
| DEC-07 | Fail-closed enforcement: each verifier command propagates its own exit status as a dedicated CI step; downstream evidence enforcement revalidates manifest + policy with digest anchors (refined; F6/H7a). |
| DEC-08 | Ratified anchors as constants: `RATIFIED_MEMBERSHIP_DIGEST` and `RATIFIED_POLICY_DIGEST` in the schema module; self-consistent recomputed candidates cannot self-authorize (refined; F5/H7b). |
| DEC-09 | Push versus PR scoping: tested-identity has PR and push variants; change-inventory is PR-scoped and correctly skipped on push events (refined; F4/F6). |
| DEC-10 | No cryptographic owner authentication: fingerprints and provenance are reviewable records, not credentials — verbatim retained. |
| DEC-11 | Owner-gated evolution via digest constant: membership/policy change only by authorized transition of the anchor — verbatim retained (implements D12). |
| DEC-12 | Development-only infrastructure, no production import: governance code is test/CI infrastructure; a87 exact-path boundary enforced — verbatim retained. |
| DEC-13 | Conditional decisions remain conditional: ratifications and exceptions are conditional on the recorded authorization — verbatim retained. |

## 8. G3-0 targeted reconciliation

Established before implementation:

- Baseline composition chain recovered through milestone history:
  `609 -> +133 -> +69 -> +102 -> +239 -> +156 -> +194 -> +1 (RR-01)
  -> +166 -> +101 = 1770` across 19 files (recorded in the ratified
  manifest `source.acceptance_chain`).
- Policy classes distinguished (§4): repository-enforced, CI-enforced,
  documented owner policy, informal conventions, unimplemented
  requirements.
- Historical evidence inventory fingerprinted (§27).
- Qualification recorded: historical **file-level** membership and era
  counts reconcile exactly through per-commit def-level diffs;
  historical **node-level** identity is not independently established at
  every era boundary.

## 9. G3-1A/1B discovery implementation

- `8c3664ae` — candidate membership manifest, evidence schema + reporter
  foundation, discovery-mode verification; 48 governance tests
  (37 verifier + 11 reporter).
- `9e9c9d7` — CI evidence path fix (non-hidden directory for
  `upload-artifact`).
- Discovery CI `46482417810` (head `8c3664ae`, pull_request, success) and
  corrected discovery CI `46491957971` (head `9e9c9d7`, pull_request,
  success). Local regression `8c3664ae` (4160 passed/14 skipped) is
  immutable evidence for `8c3664ae` and unchanged backend content at
  `9e9c9d7` — it is not claimed as a `9e9c9d7` execution.
- Discovery semantics: candidate manifests are validated for structure,
  canonical ordering, uniqueness, and internal consistency — never
  required to equal the ratified anchor merely to be discoverable.

## 10. Membership and disposition ratification

- Initial G3-1C enforcement commit `1c28a88a`: manifest status
  `ratified`, `ratification.gate` = "G3-1C conditional initial membership
  ratification", `applies_to_digest` = `f0ec242a…`; source identity
  `a7e1754c` / `f4bd9a5a`. Ratification provenance is recorded as
  reviewable provenance — "not a digital signature and not
  repository-authenticated" (manifest `ratification.note`).
- Membership: **1770** unique canonical node IDs across **19** protected
  files; membership SHA-256
  `f0ec242acc77af9f25040426d2b7dd3979e6bc3f4210190249c9505e7f428753`
  (canonical JSON of sorted node IDs).
- Policy: `disposition-policy/v2` ratified with the three approved
  conditional local exceptions (§20); policy SHA-256
  `1f2bc55c8d10797ce1aa9dccc6eebf4a7fe0e2e8e69fec43fd06583184f32350`
  (canonical semantic representation, §22).
- Distinction preserved: architecture ratification ≠ membership
  ratification ≠ disposition ratification ≠ feature-branch enforcement ≠
  accepted-main enforcement ≠ formal closure.

## 11. G3-1C enforcement implementation

Enforcement chain on each required backend CI leg:

1. `Governance manifest verification (enforce)` — dedicated step:
   `python -m governance.verify manifest --manifest
   governance/protected_manifest.json --require-ratified` (structure,
   canonical ordering, uniqueness, inventory equality, ratified status,
   and — after H7b — the exact ratified membership digest).
2. `Governance policy verification (enforce)` — dedicated step:
   `python -m governance.verify policy --policy
   governance/disposition_policy.json --require-ratified` (schema,
   closed dispositions, exception validity, and the ratified policy
   anchor).
3. `Governance tested identity (enforce)` — PR variant verifies the
   tested checkout equals `github.sha` and the merge's recorded parents
   equal `pull_request.base.sha` + head SHA; push variant verifies the
   tested checkout equals the pushed commit (F4/F6).
4. `Governance change inventory (enforce)` — PR-scoped; compares the
   changed-file inventory against the immutable base and reports
   governance-surface changes. Correctly skipped on push events.
5. `Tests` — full backend regression emitting canonical evidence.
6. `Verify governance evidence (enforce)` — revalidates manifest +
   policy (same anchors) and enforces the evidence: asserted identity,
   complete collection, every protected node `passed` or exact approved
   conditional disposition, no unauthorized protected
   skip/xfail/xpass/failure.
7. `Upload governance evidence (required)` — canonical evidence artifact.

## 12. F1–F6 findings and dispositions

| Finding | Established meaning | Disposition |
|---|---|---|
| F1 | Reporting-only inventory error — an earlier report's per-file table permuted 7 counts onto wrong files; the manifest itself was exact. | **Resolved** as a reporting correction; no source defect. |
| F2 | Canonical evidence `reason` channel could carry arbitrary skip-reason text (payloads, secrets-shaped strings, multiline) into public artifacts. | **Resolved** — closed reason classifications (`env.symlinks-not-permitted`, `env.symlink-privilege-unavailable`, fixed `unclassified` fallback), exact-match classification after documented normalization, sentinel exclusion; arbitrary reason strings rejected as malformed evidence. |
| F3 | Decision-register reconciliation — original D1–D13 and the refined register diverged in documentation. | **Resolved here** — §6/§7 preserve both registers separately; unrecoverable wording recorded as limitation. |
| F4 | Tested identity could bind to a mutable or wrong reference (e.g., PR head instead of the tested merge; base fetch ambiguity). | **Resolved** — tested-identity binds to immutable event SHAs; PR merge parents must equal `pull_request.base.sha` + head SHA. |
| F5 | Policy enforcement lacked a ratified anchor — a structurally valid but evolved policy could pass. | **Resolved** — `RATIFIED_POLICY_DIGEST` constant; semantic-policy canonicalization; enforcement fails closed on any semantic mutation. |
| F6 | Required enforcement failure propagation: run `46552851863` reported GitHub job success while governance verification produced `IDENTITY_MISMATCH` — an invalid green. | **Resolved** — commit `29e3df76` (F4 tested-identity under shallow checkout + step isolation); the additional correction commit was conditionally owner-ratified. `46552851863` remains classified **invalid governance enforcement** (§19). |

## 13. RR-04 reliability correction

- **Observed failure**: `test_compat_inflight_conflict` (compatibility
  evaluate-all 409 path) could lose its in-flight precondition — the app
  fixture's real `JobEngine` claims `queued` jobs FIFO and can complete a
  seeded mock job before the request, converting expected HTTP 409 into
  202. Source-established reliability weakness, widened on the slower
  Windows 3.12 CI leg; the reporter changes had no causal role
  (qualification preserved).
- **Authorized bounded correction**: commit
  `6d99eefa00ccd6f9ee4e2d9fccd77590ff9656fa` ("test: stabilize
  compatibility in-flight conflict regression") — `backend/tests/test_compat_u4.py`
  only, +7/−1, deterministic claim-seam control. Zero production changes.
- **Verification**: RR-04 exact-head CI `46522911677` (pull_request,
  head `6d99eefa`, success); merged-main CI `46536420929` (push, head
  `3e660b97`, success); local immutable evidence at
  `evidence/rr04-6d99eef-local-py3147/pytest-console.log` (SHA-256
  `4863a4518770567c4185d95478ae7b03e38bb47e3ae53fa89f6dc9cf95e91c4e`).
- **Merge**: `3e660b974e0ea1cdcee9093cd94736e322a5185e` (PR #209), tree
  `24b9f72b6191b44147dfc5b57a054cd8fb356173`, parents `[a7e1754c,
  6d99eefa]` — then controlled-integrated into G3 via branch merge
  `55c3e81`.
- **Coverage limitation preserved**: the queued-seed sub-case is no
  longer directly exercised after the correction (nonmaterial — same
  predicate branch); no broader scheduler or production behavior is
  claimed than the tests establish.
- **Membership impact**: none added/removed/renamed — the corrected test
  remains a protected member with identical node identity.

## 14. Controlled main integration

`55c3e81` merged accepted main (`3e660b97`, containing RR-04's `6d99eef`
and β3-B3.4/RR-03 closeouts via `a7e1754`) into the governance branch
before final acceptance, so the accepted G3 implementation was verified
against the current accepted main — the tested identity was the
in-development combination, not a stale base.

## 15. H7a/H7b final micro-hardening

**H7a — composite enforcement step masking.** The original
"Governance manifest/policy verification (enforce)" step ran two pwsh
commands in one `run:` block; live probes proved a failing manifest
verification followed by a passing policy verification yielded composite
step exit 0. No job-level bypass was ever demonstrated — the downstream
evidence-enforce step revalidated both verifiers with digest anchors.
Correction: dedicated single-command steps in both backend legs
(`Governance manifest verification (enforce)`,
`Governance policy verification (enforce)`); executed probes confirm
independent propagation (valid → 0, invalid → 1 for each; missing
evidence → 1). Downstream revalidation preserved.

**H7b — standalone manifest anchor inconsistency.** The standalone
`manifest --require-ratified` command validated structure and ratified
status but not the ratified digest. Correction: `validate_manifest(...)`
now receives `expected_digest=S.RATIFIED_MEMBERSHIP_DIGEST` when
`--require-ratified` is set — the shared validation and shared anchor
constant, no second canonicalization. Executed verification: added /
removed / renamed / same-count substituted protected-node variants all
rejected (`MEMBERSHIP_DIGEST_MISMATCH` sole violation for a
production-shaped substitution); a self-consistent candidate with a
recomputed digest and self-declared `applies_to_digest` cannot bypass the
anchor; discovery mode remains open to valid candidates.

Implementation: single commit `2abd808b174d0962de0a5328234ae3fa1ed89f23`
(tree `4e3e5186af64cf5f3fc0eefd0b50f32e68abff67`, parent `df7e454f`),
three-file boundary (ci.yml, verify.py, test_governance_verifier.py), +5
governance tests.

## 16. Final technical acceptance

- PR #208 (`feat/u5d0b-g3-governance-foundation`): final technical
  acceptance at head `29e3df7638eed2832943b8e242bc20431e66bc85`
  (tree `da2f3b9eca142490f8df558d27d818132a9ac7eb`); exact-head CI
  `46561846081` verified (synthetic merge `9a1e9373…`, parents
  `[3e660b97, 29e3df76]`); immutable local regression 4204 collected /
  4190 passed / 14 skipped / exit 0; enforcement clean.
- PR #210 (`fix/u5d0b-g3-final-enforcement-hardening`): final technical
  acceptance at head `2abd808b` (tree `4e3e5186`); exact-head CI
  `46645589416` verified (synthetic merge `da7d3725…`, parents
  `[df7e454f, 2abd808b]`); immutable local regression 4209 collected /
  4195 passed / 14 skipped / exit 0; enforcement clean.

## 17. Exact-head merge identities

| Event | Identity |
|---|---|
| PR #208 accepted merge | `df7e454f466c37ef1491dc2d1063fff493f523a3`, tree `da2f3b9eca142490f8df558d27d818132a9ac7eb`, parents `[3e660b974e0ea1cdcee9093cd94736e322a5185e, 29e3df7638eed2832943b8e242bc20431e66bc85]` |
| PR #210 implementation | `2abd808b174d0962de0a5328234ae3fa1ed89f23`, tree `4e3e5186af64cf5f3fc0eefd0b50f32e68abff67`, parent `df7e454f` |
| PR #210 exact-head CI synthetic merge | `da7d3725cff16744d164e4df37aaf99898ddb7c2` |
| PR #210 accepted merge | `e8a7e802895f78bdc3c995a8687825f8daa98434`, tree `4e3e5186af64cf5f3fc0eefd0b50f32e68abff67`, parents `[df7e454f466c37ef1491dc2d1063fff493f523a3, 2abd808b174d0962de0a5328234ae3fa1ed89f23]`, merged 2026-12-01T13:21:08Z (merge-commit method) |

The documentation merge commit and its CI identities are intentionally
not present — they do not exist yet and will be established only under a
separate authorization.

## 18. Fresh merged-main verification

Merged-main CI `46655421454` (push, attempt 1, head `e8a7e802`):
all six required contexts executed and succeeded —

| Job | ID | Result |
|---|---|---|
| changes | `142670428218` | success |
| frontend | `142670561237` | success |
| tauri-check | `142670561142` | success |
| package | `142670560986` | success |
| backend (3.12) | `142670561050` | success — 4199 passed / 10 skipped / 0 failures (4209 collected) |
| backend (3.14) | `142670561151` | success — 4199 passed / 10 skipped / 0 failures (4209 collected) |

Both backend legs: dedicated manifest and policy enforcement
`no-structural-failures`; push-mode tested-identity verified (PR variant
and change-inventory correctly skipped on push); evidence enforcement
`violations: []` with `--expect-commit e8a7e802…`; all **1770** protected
nodes passed, zero protected skips/xfails/xpasses.

## 19. Complete protected membership inventory

Membership SHA-256
`f0ec242acc77af9f25040426d2b7dd3979e6bc3f4210190249c9505e7f428753` —
1770 unique canonical nodes, 19 protected files (canonical node
convention: `tests/<file>::<name>`, pytest `rootdir: backend`,
`nodeid_prefix: tests`):

| Count | File |
|---|---|
| 46 | backend/tests/test_a7_scheduling.py |
| 9 | backend/tests/test_c4e_resources.py |
| 83 | backend/tests/test_commit_evidence_u5c1b.py |
| 91 | backend/tests/test_compat_u4.py |
| 68 | backend/tests/test_depresolve_u5b.py |
| 177 | backend/tests/test_devbind_u5d0b.py |
| 69 | backend/tests/test_execbind_u5d0.py |
| 2 | backend/tests/test_hardware_and_migrations.py |
| 50 | backend/tests/test_hw_cacheonly_u5c1a.py |
| 102 | backend/tests/test_hwid_u5d0b.py |
| 136 | backend/tests/test_pipelinedefs_u5c2a.py |
| 133 | backend/tests/test_pipelineplan_u5c2b.py |
| 68 | backend/tests/test_planpreview_u5c.py |
| 194 | backend/tests/test_runtime_acquisition_u5d0b3b2.py |
| 166 | backend/tests/test_runtime_installation_u5d0b3b3.py |
| 101 | backend/tests/test_runtime_integration_u5d0b3b4.py |
| 62 | backend/tests/test_runtime_integrity_u5d0b.py |
| 156 | backend/tests/test_runtime_reference_u5d0b3b2.py |
| 57 | backend/tests/test_runtime_u5.py |

Historical qualification (from the manifest's own `provenance`):
`historical_files_exact: true`, `historical_node_identity_exact: false`
— "per-commit def-level git diffs reconcile era counts exactly;
node-level history not independently established at every era boundary."
The manifest "ratifies current canonical identity as the initial
executable representation"; parametrized identities are recorded
verbatim, so any parametrize-mark change alters collected identity
without a def-level diff.

## 20. Exact approved disposition exceptions

Policy SHA-256
`1f2bc55c8d10797ce1aa9dccc6eebf4a7fe0e2e8e69fec43fd06583184f32350` —
`disposition-policy/v2`, default protected disposition `pass`
(pass-or-approved-skip semantics; **passing remains permitted**),
exactly three approved conditional exceptions, all
environment `local-windows-py3.14`:

| Node | Reason classification |
|---|---|
| `tests/test_execbind_u5d0.py::test_symlink_escape_refused` | `env.symlinks-not-permitted` |
| `tests/test_execbind_u5d0.py::test_gate_containment_escape_refuses` | `env.symlinks-not-permitted` |
| `tests/test_runtime_integrity_u5d0b.py::test_reparse_point_refused` | `env.symlink-privilege-unavailable` |

No protected CI skips, no protected xfails, no protected xpasses.
Unknown environments never inherit another environment's exceptions.

## 21. Governance evidence schemas

- `protected-manifest/v1`: schema, status (`candidate`/`ratified`),
  ratified flag, ratification provenance, source identity, baseline
  total, pytest rootdir/prefix, protected_files (sorted, canonical),
  file_counts, membership (sorted, unique), membership_sha256,
  authorized_renames, provenance, qualifications.
- `disposition-policy/v2`: schema, status, ratified,
  default_disposition, approved_exceptions (nodeid, environments,
  disposition, reason classification, authorization, ratified),
  discovery_proposals.
- `governance-evidence/v2`: JSONL record types `header` (asserted
  identity: commit, tree, env_key, source, CI run/attempt/job/SHA +
  interpreter + rootdir + nodeid_prefix), `collection` (status
  complete/incomplete, count, nodeids), `case` (nodeid, when
  setup/call/teardown, outcome, wasxfail, reason class), `deselected`
  (count, nodeids), `session` (status, exitstatus).

## 22. Canonicalization and fingerprint specification

- **Membership digest**: SHA-256 over canonical JSON of the sorted
  node-ID list — `json.dumps(sorted(nodeids), ensure_ascii=False,
  separators=(",", ":"), sort_keys=True)` UTF-8. (Key sorting is a
  no-op for the list but keeps one canonical serializer.)
- **Policy digest**: SHA-256 over the same canonical serialization of
  the semantic policy representation: `{schema, default_disposition,
  approved_exceptions}` where each exception contributes
  `{disposition, environments (sorted), nodeid, reason}` and exceptions
  are sorted by `(nodeid, disposition)`. Excluded nonsemantic fields:
  `status`, `ratified`, per-exception `ratified`/`authorization`,
  `discovery_proposals`, ratification provenance. Independently
  recomputed with standard-library `json` + `hashlib` (no production
  helpers invoked) — match to `1f2bc55c…`.
- **Distinction**: semantic fingerprints (digest anchors) are distinct
  from complete file hashes and Git blob identities — a blob hash binds
  bytes; a semantic digest binds enforcement-relevant content.

## 23. Enforcement workflow and failure propagation

- Every applicable enforcement command is a **dedicated single-command
  step** with independently propagated exit status; no
  `continue-on-error`; a verifier failure cannot be masked by a later
  command in the same step (H7a).
- Downstream evidence enforcement revalidates manifest + policy with
  the same anchors — defense in depth, preserved.
- PR scoping: tested-identity PR variant + change-inventory run on
  `pull_request`; the push variant + skip of PR-scoped steps on `push`.
- Path-skipped required contexts satisfy GitHub required-context
  semantics while executing nothing; reports must never represent them
  as executed.
- Failed-verification evidence is preserved, never reclassified or
  silently retried; weakening tests, adding unauthorized exceptions, or
  relaxing enforcement to obtain green is prohibited.
- Scope: verified fail-closed behavior applies to the verified
  enforcement paths above — no universal fail-closed guarantee is
  claimed.

## 24. Historical failed and invalid-green CI

| Run | Event | Head | Outcome | Disposition |
|---|---|---|---|---|
| `46482417810` | pull_request | `8c3664ae` | success | valid discovery evidence |
| `46491957971` | pull_request | `9e9c9d7` | success | valid corrected discovery evidence |
| `46507198551` | pull_request | `1c28a88a` | failure | valid failed-enforcement evidence — preserved, never reclassified |
| `46552851863` | pull_request | `55c3e81f` | success (GitHub) | **INVALID governance enforcement** — `IDENTITY_MISMATCH` produced; green job status ≠ verifier disposition; preserved as invalid |
| `46561846081` | pull_request | `29e3df76` | success | final G3 exact-head enforcement evidence |
| `46575049628` | push | `df7e454f` | success | final G3 merged-main enforcement evidence |
| `46522911677` | pull_request | `6d99eefa` | success | RR-04 exact-head |
| `46536420929` | push | `3e660b97` | success | RR-04 merged-main |
| `46645589416` | pull_request | `2abd808b` | success | H7a/H7b exact-head enforcement evidence |
| `46655421454` | push | `e8a7e802` | success | H7a/H7b merged-main enforcement evidence |

## 25. Governance infrastructure test protection

Evolution verified against git history (top-level test functions,
AST-counted):

| Stage | Commit | Verifier | Reporter | Total |
|---|---|---|---|---|
| Discovery foundation | `8c3664ae` | 37 | 11 | 48 |
| Initial enforcement | `1c28a88a` | 52 | 14 | 66 |
| Final F2–F6 implementation | `29e3df76` | 63 | 15 | 78 |
| H7a/H7b implementation | `e8a7e802` | 68 | 15 | 83 |

The five H7 tests (`test_h7a_dedicated_manifest_policy_steps`,
`test_h7b_manifest_enforce_digest_anchor`,
`test_h7b_altered_membership_variants_rejected`,
`test_h7b_discovery_mode_open_to_candidate`,
`test_h7b_enforce_rejects_altered_manifest_in_evidence_path`) were added
**outside the protected manifest** — governance infrastructure tests are
Tier 2 (§26), not Tier 1 members. Full regression execution (4209) and
protected membership (1770) remain distinct sets.

## 26. Protected membership evolution

Tier structure:

- **Tier 1 — mechanically protected regression membership**: the exact
  ratified 1770-node membership, digest `f0ec242a…`, plus the ratified
  disposition policy and required canonical evidence. Unauthorized
  membership changes are rejected by `MEMBERSHIP_DIGEST_MISMATCH` /
  inventory violations in enforce mode.
- **Tier 2 — governance-sensitive infrastructure**: the 83 governance
  tests, `verify.py`, `reporter.py`, `evidence_schema.py`,
  `protected_manifest.json`, `disposition_policy.json`, the CI workflow
  enforcement steps, the path classifier and its tests, and
  governance-sensitive documentation. Tier 2 is covered by the
  mechanical change-inventory step (PR-scoped) plus required checks —
  it has **no** independently ratified node-level membership manifest,
  and none is claimed. Governance-semantic changes require explicit
  owner review.

Owner-gated Tier 1 evolution procedure (documentation only — no
evolution is performed or authorized by this document):

1. Explicit milestone scope and authorization.
2. Candidate membership discovery.
3. Exact old-versus-new node inventory.
4. Review of additions, removals, renames, parameter-identity changes.
5. Review of proposed disposition-policy changes.
6. Exact proposed membership and policy fingerprints.
7. Explicit owner ratification.
8. Authorized manifest/policy/anchor transition.
9. Immutable local verification.
10. Exact-head CI.
11. Exact-head merge authorization.
12. Fresh merged-main enforcement.
13. Baseline promotion and formal closure.

Candidate discovery is not ratification; internally recomputed
fingerprints cannot authorize themselves; procedural owner authorization
is distinct from mechanical validation. The 83 governance tests are not
automatically admitted to Tier 1; future admission requires a separate
owner-approved membership evolution.

## 27. Evidence custody and retention

| Evidence class | Custody | Notes |
|---|---|---|
| GitHub canonical evidence artifacts | run artifacts, intended 90-day retention target; existing config preserved (no retention change made) | canonical `evidence-*.jsonl` only — no separate verification-result file is packaged; verify output resides in job logs |
| GitHub job logs | platform retention limits apply | not equivalent to retained canonical evidence |
| Local canonical evidence | create-only files (e.g. `backend/governance-evidence/*.jsonl`, `evidence/*`) | create-only local storage is not tamper-proof archival storage |
| Local verification-result files | create-only (`verify-local-*.json`) | preserved where generated |
| Local console logs | preserved where they exist | see §30 limitation |
| Repository-tracked closure summaries | this document, prior closeouts | historical closeouts unmodified |

Raw local diagnostic logs are not uploaded as public canonical
artifacts. New evidence is kept outside the historical fingerprint set
(§28/§32).

## 28. Historical G3 artifact custody

Retained create-only local copies (under `evidence/`); all GitHub
artifacts live (not expired) at documentation time:

| Artifact | Name | Run (attempt) | Asserted commit / tree | Env | Evidence SHA-256 |
|---|---|---|---|---|---|
| `15449097093` | `governance-evidence-backend-312-46561846081-1` | `46561846081` (1) | `9a1e9373…` / `da2f3b9e` | ci-windows-py3.12 (3.12.10) | `ac95ccc3c255b23c0d72c69c8ea55d2406883d0d8915b7b20872c558b682768e` |
| `15449227325` | `governance-evidence-backend-314-46561846081-1` | `46561846081` (1) | `9a1e9373…` / `da2f3b9e` | ci-windows-py3.14 (3.14.10) | `47a3b277a303938a921fc25db7263b8296612e8c9ccc64937b779df9f52e256c` |
| `15454775731` | `governance-evidence-backend-312-46575049628-1` | `46575049628` (1) | `df7e454f` / `da2f3b9e` | ci-windows-py3.12 | `bea2ffea921bf293088074bc9074a3ebeb81ad7353d6a7665b8c2c7db4aa5fa6` |
| `15455890732` | `governance-evidence-backend-314-46575049628-1` | `46575049628` (1) | `df7e454f` / `da2f3b9e` | ci-windows-py3.14 | `57c847023c0f29845987a47fb055f7a42903c2c35d80541478900028a67f2938` |
| `15491691248` | `governance-evidence-backend-312-46645589416-1` | `46645589416` (1) | `da7d3725` / `4e3e5186` | ci-windows-py3.12 | `029af9b013f63fcfaf3cf217efc3b9487a7fecf077b7f15b3f7c01b12fd6886a` |
| `15490169864` | `governance-evidence-backend-314-46645589416-1` | `46645589416` (1) | `da7d3725` / `4e3e5186` | ci-windows-py3.14 | `eda566365e7ddfa7f558d104b73e38106d7f4cb313e779f5629ba8dc42ac22fd` |
| `15495458981` | `governance-evidence-backend-312-46655421454-1` | `46655421454` (1) | `e8a7e802` / `4e3e5186` | ci-windows-py3.12 | `4381e495e53eef8196908076b0b13847f49483dd298264f5108af126ddfd3c52` |
| `15496602793` | `governance-evidence-backend-314-46655421454-1` | `46655421454` (1) | `e8a7e802` / `4e3e5186` | ci-windows-py3.14 | `d67239bca9c071ee3df835f04f8e27fdc76e3d27e47b81d917cc260f8f0eeba7` |

Retention locations: `evidence/g3-1c-29e3df76-ci-46561846081/`,
`evidence/g3-1c-df7e454f-ci-46575049628/`,
`evidence/g3-h7-2abd808b-ci-46645589416/`,
`evidence/g3-h7-e8a7e802-ci-46655421454/`. Membership digest
`f0ec242a…` and policy digest `1f2bc55c…` verified within each.
All 1770 protected dispositions `passed` in every CI artifact.
CI artifacts contain canonical evidence JSONL only — separate
verification-result files were never packaged.

## 29. Final merged-main canonical artifacts

§28 rows 7–8 are the final merged-main pair (`15495458981` /
`15496602793`, run `46655421454` attempt 1, jobs backend-312/314,
asserted `e8a7e802` / `4e3e5186`). Retained at
`evidence/g3-h7-e8a7e802-ci-46655421454/`. No verification-result file
is represented beyond what the artifacts contain.

## 30. Historical console-log limitation

The original raw console log for the final `29e3df76` local execution
was **not retained to disk** — a recorded, nonmaterial limitation. The
original canonical evidence (`27a623bc…`) and verification-result
(`3f9b2ecf…`) files for that run remain available and byte-exact; the
log is not recreated and no other run's log substitutes for it.
Available earlier logs (g3-1b-8c3664ae, g3-1c-1c28a88,
rr04-6d99eef) and the final H7 local console log are preserved.

## 31. Final H7 local evidence

Immutable execution at `2abd808b` / `4e3e5186` (Windows, CPython
3.14.7, pytest 9.2.0, approved FFmpeg n9.0.2): 4209 collected, 4195
passed, 14 skipped, zero failures/errors, exit 0, 2209.79s; protected
dispositions 1767 passed + the 3 approved conditional local skips.

| File | SHA-256 |
|---|---|
| `backend/governance-evidence/evidence-local-h7.jsonl` | `c922e7d56c23e58c9d101cce2058b06821010a494837eb13040bf4a7e44e52ef` |
| `backend/governance-evidence/console-local-h7.log` | `92d6f9a57b32345e0b365e8e6e3c39b32e969991cb539c1b0f0f1fc1037e4169` |
| `backend/governance-evidence/verify-local-h7.json` | `f116f251836d0880a6594d7fdf29cb43e07fee799b37a3b1f5026cd616ae4bbc` |

## 32. Historical evidence preservation

Preserved (unchanged, outside the new evidence set): discovery CI
`46482417810`; corrected discovery `46491957971`; failed enforcement
`46507198551`; invalid-green `46552851863`; final G3 exact-head
`46561846081`; final G3 merged-main `46575049628`; RR-04 exact-head
`46522911677`; RR-04 merged-main `46536420929`; H7 exact-head
`46645589416`; H7 merged-main `46655421454`; four accepted historical
regression logs; recovered RR-03 original + retained matching copy; the
original 14 untracked evidence artifacts; retained pre-n3 fixture
paths (byte identity not claimed); all retained branches.

Recomputed fingerprints (14 untracked `docs/{a8,c1,c2}-evidence/`
artifacts): multiset
`586785c5d8cdb830bbf7e91e049b7203b03b117bf2074d00b78cc7f7d4ee79a1`;
path-bound
`314212c77afd82c63d0dc55bfd15ef31f48bf802b40f2eb95620bef956167f14` —
both match. RR-04 local log SHA-256
`4863a4518770567c4185d95478ae7b03e38bb47e3ae53fa89f6dc9cf95e91c4e` —
match.

## 33. F2 sentinel evidence mapping

| Objective | Existing test identities |
|---|---|
| Arbitrary skip-reason exclusion | `test_skip_reason_is_closed_classification_channel`, `test_evidence_is_public_safe_bounded` (reporter) |
| Xfail marker exclusion | `test_evidence_records_allowlisted_fields_only` (reporter — `SENTINEL-XF-22dd` absent) |
| Strict-xpass message exclusion | `test_evidence_records_allowlisted_fields_only` (allowlisted keys only); outcome preserved by `test_xfail_xpass_and_strict` (reporter) / `test_evidence_xfail_xpass_dispositions` (verifier) |
| Exception-message exclusion | `test_evidence_no_exception_output_or_traceback_sentinels` (reporter — `SENTINEL-EXC` absent, no `Traceback`) |
| Captured stdout/stderr exclusion | `test_evidence_no_exception_output_or_traceback_sentinels` (reporter — `SENTINEL-OUT` to print+stderr absent) |
| Unknown-reason fallback | `test_f2_reason_classification_closed_set` (verifier — lookalikes, case variants, non-str, `None` → `unclassified`), `test_f2_reviewed_reason_classified_deterministically` (reporter) |
| Arbitrary reason-string rejection | `test_f2_reason_field_rejects_arbitrary_text` (verifier — `MALFORMED_EVIDENCE`), `test_f2_legacy_v1_evidence_and_policy_rejected` |
| Unclassified protected skip never approved | `test_f2_unclassified_protected_skip_never_approved` (verifier — `UNAPPROVED_DISPOSITION`) |
| Unprotected unclassified observable | `test_f2_unprotected_unclassified_skip_observable` (verifier, discovery mode) |

Canonical evidence is public-safe by construction (allowlisted fields
+ closed reason channel). This is distinct from CI console-output
confidentiality, which is not claimed — no comprehensive secret
detection exists.

## 34. H1–H9 final compliance record

| Gate | Disposition | Basis |
|---|---|---|
| H1 membership custody | PASS | exact 1770-node equality, digest anchored in enforce mode (standalone + downstream) |
| H2 ratification gates | PASS | self-declared provenance insufficient; anchor enforced; candidate discovery preserved |
| H3 conditional disposition semantics | PASS | exactly 3 approved local-only exceptions; unclassified protected skips never approved |
| H4 public-safe evidence | PASS | allowlisted fields + closed reason channel; sentinel exclusion tested (§33) |
| H5 evidence completeness | PASS | header/collection/case/deselected/session complete in all verified artifacts |
| H6 accepted-base change detection | PASS | PR change-inventory executed and clean; correctly push-scoped |
| H7 required CI failure propagation | PASS — **H7a and H7b resolved** | dedicated propagating steps (executed probes) + standalone anchor; green CI corroborates, does not establish; no historical job-level bypass demonstrated |
| H8 immutable verification | PASS | local + CI evidence bound to exact commits/trees/event SHAs |
| H9 a87 compatibility | PASS | exact-path source-boundary scan preserved; no `runtime_acquisition` references added |

## 35. Contract and migration preservation

Unchanged through G3: `rref:v0`, `racq:v0`, `rgen:v0`, `rtq:v1`,
`lcfg:v1`, `hwid:nv/v1`, `execbind:v1`, `identity_cached()`,
`evidence_cached()`, ten fingerprints, migration head `0030_u4`,
acquisition / installation / controlled-integration foundations,
RR-01/RR-02/RR-03 formal closures, RR-04 technical correction, GOV-01
guidance, a87 exact-path source-boundary semantics. Non-activation
envelopes preserved: `production_trust: false`,
`execution_eligible: false`, `operational_qualification:
"unestablished"`, `trusted_enrollment: "unestablished"`,
`installation_publication: "not_performed"`.

## 36. Remaining milestone holds

G1 repository configuration changes; G1-R1 implementation; protected
membership or policy evolution; governance schema evolution; β3-B4,
β3-C, β3-D, β3-E; M4.1; C4 (all 47 human checks); C5; DeepSeek B2b live
validation; RR-05. No provider calls, API expenditure, real
acquisition, new live runtime validation, trusted enrollment,
production publication, or production runtime activation.

## 37. Remaining limitations

- Procedural owner authorization is not independently authenticated by
  G3 — fingerprints are reviewable provenance, not credentials.
- G1-R1 remains deferred (§5).
- Historical exact node identity is not established for all earlier
  checkpoints (`historical_node_identity_exact: false`).
- Three exact approved conditional local skips exist under
  `local-windows-py3.14`; unknown environments inherit nothing.
- Original G3 final (`29e3df76`) raw console log unavailable (§30).
- CI artifacts contain canonical evidence only; verification-result
  files were never packaged.
- GitHub artifact and job-log retention limits apply; create-only local
  storage is not tamper-proof archival storage.
- No universal public-output confidentiality guarantee; no
  comprehensive secret detection.
- No universal fail-closed security guarantee beyond verified
  enforcement paths.
- H7a historical weakness established at **step level** — no
  historical job-level bypass was demonstrated.
- RR-04 historical causation qualification (claim-window widening, no
  reporter causation) and queued-state coverage limitation preserved.
- Governance infrastructure tests remain outside the protected
  manifest.
- D1/D2 original register wording unrecoverable (§6); DEC-01–DEC-09
  wording reconstructed from implementation evidence (§7).
- Local 14-skip aggregate = 3 approved + 11 unprotected environmental
  skips; historical totals are not forced.

## 38. Formal closure effectiveness criteria

Technical completion is already established. Formal G1/G3 and RR-04
closure becomes **effective** only after:

1. Owner final documentation acceptance.
2. Authorized exact-head documentation merge (merge-commit,
   `--match-head-commit`).
3. Exact merged-main identity verification (parents, tree).
4. Fresh merged-main CI — all six contexts executed successfully.
5. Successful applicable governance enforcement on merged main.
6. Historical evidence preservation reconfirmed.
7. Final accepted checkpoint promotion.

Until then, formal closure is **proposed, not effective** — stated
plainly because documentation itself cannot close what only the
verified merge sequence closes.

## 39. Proposed next runtime milestone

**β3-B4 — Explicit Reference Enrollment Architecture Readiness
Assessment** (proposed next authorization only; not begun under this
document). A future assessment must distinguish synthetic enrollment
architecture from actual trusted enrollment; G1-R1 prerequisites remain
mandatory before actual trusted enrollment, operational qualification,
or production activation.
