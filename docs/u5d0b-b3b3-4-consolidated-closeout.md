# U-5d-0b β3-B3.4 — Controlled Acquisition-to-Installation Integration

Consolidated technical acceptance and handoff record. This document is the
single canonical closeout for β3-B3.4 and the consolidated formal
documentation closure record for RR-03.

- Repository: `mrgwart1977/AtomicAIStudio`
- Accepted merged-main checkpoint: `0c63d1db9c46078863eabd4f74e7dac5319b7dc1`
- Accepted merged-main tree: `e04ff520a17a64a4edbe6807e5063e8d08738440`
- Status: technically accepted, exact-head merged, merged-main verified.
  Formal closure and baseline promotion remain owner-gated (§37).

---

## 1. Executive closure summary

β3-B3.4 delivered controlled synthetic acquisition-to-installation
integration under the accepted Alternative D architecture: an in-process
coordinator (`runtime_integration.py`) that performs a genuine synthetic
acquisition under operation-owned input custody, associates the supplied
synthetic authority context to the operation, reconstructs the exact
acquisition permit, re-executes the same-context authorization requery,
produces internal handoff evidence, and invokes the existing versioned
synthetic installation foundation with accurate publication and terminal
dispositions under exact module/symbol isolation.

The work merged via PR #205 at `0c63d1db` after final technical
acceptance at `da6321e`, with immutable combined local regression and
fresh merged-main CI `46439727309` both green — all six jobs executed and
succeeded.

RR-03 delivered a deterministic model-import fixture correction —
replacement of a nondeterministic random fixture
(`os.urandom(64) + b"PK" + os.urandom(32)`, which could accidentally
satisfy the safetensors byte-8 opening-brace heuristic) with the exact
deterministic 98-byte fixture `b"\x00" * 64 + b"PK" + b"\x00" * 32`.
RR-03 merged via PR #206 at `e787f105` with merged-main CI `46340070331`
green. Its formal closure is consolidated into this document.

101 permanent integration regression cases were added (55 original +
16 H1–H6 + 15 Group K + 15 Group L); RR-03 added zero. The proposed
post-closure protected baseline is 1770; the effective protected baseline
remains 1669 until this closeout is separately authorized, merged and
verified on main.

Both milestones are **technically complete, merged and verified** — not
formally closed. Formal closure and baseline promotion become effective
only after this documentation is separately authorized, exact-head merged
and successfully verified on fresh merged-main CI.

## 2. Owner authorization history

Each stage ran under a separate explicit owner authorization:

1. β3-B3.4 architecture readiness assessment authorization (Alternative D
   identified; DEC-01–DEC-15 decision register produced).
2. Owner architecture decision register disposition plus targeted
   AR1–AR8 reconciliation and GOV-01 (G2/G4 contributor/roadmap)
   documentation authorization.
3. β3-B3.4 implementation authorization — exact bounded file boundary —
   foundation commit `e35bc7f`.
4. H1–H6 acceptance-hardening authorization (`cc5ab0d`).
5. Controlled accepted-main integration authorization (`7e650db` —
   integration of RR-03 merged main).
6. Initial F2 bounded exact-type input-custody correction authorization
   (`0683392`).
7. Final Q1/Q3 bounded correction, final technical acceptance, exact-head
   merge and merged-main verification authorization (`da6321e` → merge
   `0c63d1db` via PR #205).
8. This consolidated β3-B3.4 + RR-03 formal closure documentation and
   conditional baseline-promotion preparation authorization (this
   document).

## 3. Exact accepted repository identities

| Identity | Value |
|---|---|
| Accepted merged-main commit | `0c63d1db9c46078863eabd4f74e7dac5319b7dc1` |
| First parent (accepted RR-03 main) | `e787f105e4a3df6ea72c75c81d1d909296a3d7b5` |
| Second parent (final integration head) | `da6321ed650db073ace45b53946ad0291645a61a` |
| Merged-main tree | `e04ff520a17a64a4edbe6807e5063e8d08738440` |
| Accepted merged-main CI | `46439727309` (event push, attempt 1, success) |
| Migration head | `0030_u4` (`app/db/alembic/versions/0030_u4_compat_verdicts.py`) |
| Repository ruleset | `26991619` (active, unchanged) |
| Integration production blob | `59833e49f28ccc7c3a501361371b0934a0129607` |
| Integration test blob | `7a7ea5553ac3834f4e67f8914c6b2f990faf34b7` |
| Acquisition test blob (unchanged) | `4ab871e728b83d1c2776962b938245cde6f5cf85` |
| RR-03 `test_model_import.py` blob | `9355a32de34f87d208ffa7da4341465779b3cd8c` |

PR dispositions: PRs #199–#204 merged and closed; PR #205 merged and
closed; PR #206 merged and closed. Feature branch
`feat/u5d0b-beta3b3-4-integration-foundation` retained at
`da6321ed650db073ace45b53946ad0291645a61a`. No protection bypass or
history rewrite occurred.

## 4. Formal closure status and conditional effectiveness

Prior formal closures preserved: β3-B3.1 architecture assessment
accepted; β3-B3.2 formally closed; β3-B3.3 formally closed; RR-01
formally closed; RR-02 formally closed; GOV-01 formally closed; G2
formally closed; G4 formally closed.

β3-B3.4 and RR-03 are recorded as technically complete, merged and
verified. Neither is declared formally closed by this document:
formal closure and the proposed baseline promotion to 1770 become
effective only after this closeout documentation is separately
authorized, exact-head merged and verified on fresh merged-main CI.
G1 and G3 remain held. No previously accepted milestone is reopened.

## 5. β3-B3.4 architecture history

The β3-B3.4 architecture readiness assessment evaluated integration
alternatives and recommended **Alternative D**: a controlled in-process
coordinator that performs a real synthetic acquisition, produces internal
handoff evidence binding the acquisition result to the operation and its
supplied authority context, reconstructs the exact acquisition permit,
re-executes the same-context authorization requery, and invokes the
existing installation foundation — without any new public contract,
durable receipt, persistence, live revocation refresh or production
activation. Controlled orchestration with internal handoff evidence was
selected because it exercises the genuine acquisition and installation
code paths end to end while keeping the synthetic trust boundary honest:
no authenticated durable provenance, no independently authenticated
reauthorization, and no trusted enrollment or operational qualification
was claimed or implemented.

### 5.1 Owner decision register (DEC-01–DEC-15)

The owner recorded fifteen architecture dispositions:

- **DEC-01 Threat model** — bounded synthetic integration threat model
  approved (subject to AR2–AR7); no claimed resistance to arbitrary
  malicious in-process code, host compromise or privileged compromise.
- **DEC-02 Protected a87 transition** — filename-substring exemption
  rejected; an explicit protected-test transition using exact
  repository-relative path authorization was approved, preserving and
  strengthening the original non-activation/isolation objective.
- **DEC-03 Integration architecture** — Alternative D conditionally
  approved: controlled in-process coordinator with internally produced
  acquisition evidence and operation-bound association evidence;
  durable authenticated evidence deferred.
- **DEC-04 Authority association** — same-context association within the
  bounded synthetic operation approved; same-object identity or type
  validation is not equated with independently authenticated authority
  issuance.
- **DEC-05 Permit and operation continuity** — controlled acquisition
  permit custody and operation binding approved (subject to AR4);
  revocation queries are not permit reauthorization.
- **DEC-06 Revocation timing** — immutable supplied-snapshot continuity
  approved; no live revocation, refreshed snapshots or detection of
  newly issued revocations claimed.
- **DEC-07 Replay/idempotency** — fail-closed duplicate-acquisition and
  idempotent-install semantics approved.
- **DEC-08 Handoff persistence** — in-process-only handoff evidence
  approved; durable handoff deferred.
- **DEC-09 Restart behavior** — filesystem observational reconciliation
  only; no resumable-handoff API.
- **DEC-10 Isolation-test strategy** — approved path-based audit
  transition with new audit coverage rather than an a87 amendment.
- **DEC-11 Contract changes** — none required; no public contract
  proposed.
- **DEC-12 Source boundary** — one new module plus one new test suite
  (with the authorized ROADMAP record), zero protected-file edits.
- **DEC-13 Standalone install fabricability** — accepted residual: the
  integrated API excludes external envelopes while standalone synthetic
  `install()` retains its accepted fabricability limitation
  (`test_i87_standalone_install_fabricability_unchanged` documents this
  honestly).
- **DEC-14 Governance sequencing** — G2/G4 documentation milestone
  before implementation approved (GOV-01).
- **DEC-15 Milestone decomposition** — single checkpointed milestone
  approved.

### 5.2 Targeted reconciliation (AR1–AR8)

- **AR1** — protected isolation transition: the recursive production
  import/activation audit (`test_a87`) migrated from a filename-substring
  exemption to an exact repository-relative path authorization list.
- **AR2** — authority association and authenticity: same-context
  association semantics documented; no authenticated issuance claimed.
- **AR3** — immutable revocation snapshot semantics: the supplied
  revocation snapshot is fixed for the operation; no live refresh.
- **AR4** — exact permit and operation continuity: the acquisition-time
  permit is reconstructed exactly and the same supplied authority context
  is required for requery.
- **AR5** — replay and idempotency: duplicate acquisition fails closed;
  installation retry is idempotent.
- **AR6** — staging ownership and reconciliation: coordinator staging is
  operation-owned; reconciliation is observational only.
- **AR7** — mutable input and operation custody: the coordinator takes
  bounded custody of caller inputs (structured-input validation and
  snapshot) before transport.
- **AR8** — revised integration regression matrix: the canonical
  IR1–IR5 requirement mapping against the permanent test suite.

### 5.3 Canonical IR1–IR5 mapping

- **IR1** — exact-path acquisition/coordinator isolation and
  module/symbol audit: `test_a87_no_production_import_or_activation`
  (preserved verbatim), `test_i82_coordinator_ast_audit`,
  `test_i83_coordinator_reference_isolation`,
  `test_i84_coordinator_reference_negative_fixtures`,
  `test_j10_h3_audit_negative_fixtures_detect`,
  `test_j11_h3_audit_positive_fixtures_accept`.
- **IR2** — reachable authorization and revocation scenarios:
  `test_i10_subclass_authority_refused`,
  `test_i11_unsupported_authority_refused`,
  `test_i12_absent_authority_refused`,
  `test_i13_revoked_snapshot_refused_before_transport_and_install`,
  `test_i14_missing_acquire_permission_refused`,
  `test_i15_missing_extract_permission_no_completed_acq`, plus the
  valid-permit path in `test_i01`/`test_i03`.
- **IR3** — bounded operation-owned input custody including stable roots
  and callback associations: `test_j01`, `test_j02` (reference custody),
  `test_j03`–`test_j09` (bounded inputs), `test_i25` (node bound),
  `test_i20`–`test_i23` + `test_i63` (callback-window
  mutation/exception), `test_i24`, `test_i26`, `test_i27`, `test_i51`,
  `test_i60`, `test_i61`, `test_i62` (root
  association/concurrency/closure), `test_j13`–`test_j16`
  (callback-cwd, arrangements, alias, reparse).
- **IR4** — exact permit reconstruction and same-context requery:
  `test_i16_permit_requery_agrees_with_acquire_time` (primary),
  `test_i17_injected_handoff_permit_corruption_refused` (labeled fault
  injection).
- **IR5** — accurate publication and terminal dispositions:
  `test_i30`–`test_i34`, `test_i40`–`test_i48`, `test_i52`, `test_i53`,
  `test_i70`–`test_i72`, `test_i86`.

This canonical mapping was itself the subject of finding F1 (§12): a
prior report mislabeled IR associations; the corrected mapping above is
the accepted one. The five non-activation declarations (§22) are not a
substitute for this V4 requirement mapping.

### 5.4 Prerequisites and boundary

- GOV-01 (G2/G4 contributor guidance and roadmap decisions) was a
  documented prerequisite and was completed before implementation.
- Exact implementation boundary: one new module
  (`backend/app/domain/runtime_integration.py`), one new suite
  (`backend/tests/test_runtime_integration_u5d0b3b4.py`), plus the
  authorized ROADMAP record — zero protected-file edits.
- Threat model: synthetic, in-process. No public integration contract,
  no durable receipt, no new persistence, no live revocation refresh,
  no production activation.

## 6. Complete implementation ancestry

The feature-side ancestry is exactly five commits:

| Commit | Role |
|---|---|
| `e35bc7f666add60a3c3524983a53512954b227d9` | Original implementation (55 cases) |
| `cc5ab0da2ae6fab73c4d8f0e1027cb7d2931bf0e` | H1–H6 acceptance hardening (+16 cases) |
| `7e650dbd37ff6a242ba03a9e8f1874cf87fa1875` | Controlled accepted-main integration (parents `cc5ab0da…`, `e787f105…` — RR-03 merged main) |
| `0683392112284350deee06f23bc58fe16b1cf31f` | Initial F2 bounded correction (+15 Group K cases) — historically blocked checkpoint, NOT retroactively technically accepted |
| `da6321ed650db073ace45b53946ad0291645a61a` | Final Q1/Q3 correction (+15 Group L cases) — finally accepted head; authored tree `e04ff520a17a64a4edbe6807e5063e8d08738440` |

Historical blocked checkpoints (notably `0683392`, where Gate 7 correctly
blocked final acceptance pending Group L coverage of the exact-identity
admission and UTF-8 encoding edges) are preserved as blocked; they are
not retroactively reclassified. Final acceptance applies only at
`da6321e`.

## 7. Original implementation and historical failure

The original implementation commit `e35bc7f` delivered 55 permanent
integration cases under the accepted architecture and initially passed
exact-head CI. The subsequent original full local regression failed:

- 4080 collected, 4065 passed, 14 skipped, **one failed**.
- Historical failing test: `test_model_import.py::test_unknown_format_refused`.
- The original traceback was not retained; the exact historical failure
  cause was **not conclusively established**. This result is preserved
  as a failure — it is not reclassified as a pass, and RR-03 did not
  conclusively prove the cause of that historical failure.
- Owner disposition: address the independently demonstrated fixture
  defect separately (RR-03, §§8–10).

## 8. RR-03 — independently demonstrated reliability defect

The original model-import negative-path fixture was:

```python
os.urandom(64) + b"PK" + os.urandom(32)
```

Existing format-sniffing behavior identifies GGUF through the leading
magic bytes and applies a safetensors heuristic through a byte-8
opening-brace check. Because the fixture's tail 32 bytes were random, a
random fixture could accidentally satisfy the supported-format heuristic,
producing nondeterministic test behavior.

The demonstrated fixture defect was **pre-existing and independent of the
new integration coordinator** — the coordinator does not touch the
model-import path. The record preserves the distinction between the
independently demonstrated nondeterministic fixture behavior (proven)
and the unproven exact cause of the original historical failure
(unproven). The historical failure is not described as conclusively
diagnosed.

## 9. RR-03 — exact bounded correction

Deterministic replacement fixture:

```python
b"\x00" * 64 + b"PK" + b"\x00" * 32
```

- Exact fixture length: **98 bytes** (the E1 reporting correction — the
  original description inaccurately stated 96 bytes — is preserved).
- Correction commit: `2a6d9a81461192b659e91c2cc45edce2e080011d`.
- Changed file: `backend/tests/test_model_import.py` only, +4/−1.
- Resulting blob: `9355a32de34f87d208ffa7da4341465779b3cd8c`.
- No production behavior changes; the real asynchronous model-import job
  is preserved; strict failed-state and `unsupported_format` assertions
  are preserved; existing test membership is preserved; no additional
  collected cases; no weakening of regression coverage.

## 10. RR-03 — verification and merge history

- Corrected case executed 20/20 consecutive successful runs; the
  model-import and applicable related focused batches passed; acquisition
  and installation regression preservation verified.
- Full immutable local regression: 4025 collected, 4011 passed,
  14 skipped, zero failures/errors/teardown.
- Exact-head CI `46334081099`: both backend jobs 4015 passed, 10 skipped.
- PR #206 exact-head merge: merge commit
  `e787f105e4a3df6ea72c75c81d1d909296a3d7b5`, merged tree
  `0c4fd5b919b390e787a83daa4d2af7e8fd06ccdd`.
- Fresh merged-main CI `46340070331`: all six jobs executed and
  succeeded; both merged-main backend jobs 4015 passed, 10 skipped.
- Effective protected baseline unchanged at 1669 (RR-03 adds zero cases).

RR-03 is technically complete and verified; its formal documentation
closure is consolidated into this milestone (this document).

## 11. H1–H6 acceptance hardening history

H1–H6 added 16 permanent regression cases (`test_j01`–`test_j16`), taking
the integration collection from 55 to 71, and hardened the coordinator:

- **H1** — operation-owned reference custody: the coordinator takes a
  bounded snapshot of the caller's reference so post-handoff caller
  mutation cannot affect the operation (`test_j01`, `test_j02`).
- **H2** — bounded structured-input validation and snapshot custody:
  `_bounded_structure` validates and deep-copies selection, release
  metadata and reference structures under numerical budgets before
  transport (`test_j03`–`test_j09`).
- **H3** — exact module/symbol isolation: source audit plus positive and
  negative fixtures proving the coordinator performs no production
  import or activation (`test_j10`–`test_j12`, with `test_i82`–`test_i84`).
- **H4** — cross-process contention and terminal dispositions:
  lock-protocol and terminal-disposition evidence under the accepted
  (narrower) cross-process scope.
- **H5** — stable roots and early unsafe-overlap refusal: staging roots
  inside the install namespace (and vice versa) refused before transport
  (`test_i26`, `test_i27`, `test_j13`–`test_j15`).
- **H6** — accurate V4 mapping: the canonical IR1–IR5 mapping (§5.3)
  recorded honestly.

The controlled integration commit `7e650db` then brought accepted
RR-03 main (`e787f105`) into the feature ancestry; the original
acquisition and installation foundations were preserved unchanged.

## 12. F1–F6 final acceptance history

The F1–F6 findings and their final dispositions:

- **F1** — corrected IR1–IR5 mapping: a reporting discrepancy in which a
  prior report mislabeled IR associations. Reconciled to the canonical
  mapping in §5.3. **Accepted.**
- **F2** — `_bounded_structure` `isinstance` subclass-admission defect:
  a material implementation defect affecting H2/IR3 — subclass instances
  of dict/list/tuple/str/int/float were admitted, exposing validation
  hooks (`len`/`items`/`encode`) and deepcopy hooks
  (`__deepcopy__`/`__reduce_ex__`) and allowing the owned snapshot to
  diverge from the validated content. **Initially corrected at `0683392`
  but subsequently found incomplete** (the `in (list, tuple)` form still
  used equality-based admission — Q1 — and the strict UTF-8 accounting
  could raise — Q3). **Finally resolved at `da6321e` through the Q1/Q3
  correction.**
- **F3** — exact isolation audit: recursive isolation and a87
  preservation, negative/positive audit fixtures. **Verified accepted.**
- **F4** — actual cross-process contention test scope: accepted the
  narrower cross-process evidence scope (lock-protocol and
  terminal-disposition evidence). **Accepted.**
- **F5** — staging-name derivation equivalence, exception-path and
  early-refusal assessment, stable-root/overlap coverage. **Verified
  accepted.**
- **F6** — reparse execution and skip-policy reconciliation: reparse
  regression evidence and approved platform-skip semantics accepted
  (`test_j16` inference-grade on non-applicable platforms, with targeted
  local pass). **Accepted.**

Group K (`0683392`) contributed 15 permanent cases — `test_k01`–`test_k15`
(see §15 for the composition note); integration collection after Group K
was 86. `test_k10`'s original end-to-end subclass-copying substitution
objective is preserved.

## 13. Q1 — exact-identity admission defect and resolution

The demonstrated defect: dispatch used equality-based type admission —

```python
type(node) in (list, tuple)
```

Because `in` uses `__eq__`, a caller-controlled metaclass equality could
execute arbitrary code during dispatch; unsupported objects could be
admitted as containers; caller-controlled traversal could execute;
deep-copy dispatch could be influenced; stateful traversal could produce
divergent validated and copied content; and the public coordinator
custody guarantee could be violated. In the demonstrated probe the
independent acquisition refused the substituted content — the probe did
**not** produce synthetic publication, and no such claim is made.

Final correction at `da6321e`: identity-only dispatch —

```python
node_type is list or node_type is tuple
```

with `is`-identity checks for every supported exact built-in type across
the dispatch (dict keys `type(k) is not str`; list/tuple; str;
`node is None or t is bool`; int with signed-64 bound; float with
`math.isfinite`; else unsupported). Final source verification confirmed
all supported types are exact builtins. Finite-float validation and
signed-64 integer restrictions are preserved. A float-branch enumeration
omission in a prior report is recorded as a resolved reporting
discrepancy (§19).

## 14. Q3 — controlled encoding disposition defect and resolution

The demonstrated defect: strict UTF-8 accounting inside
`_bounded_structure` could let a `UnicodeEncodeError` escape rather than
produce a controlled refusal.

Final correction: a narrowly scoped `UnicodeEncodeError` handler (source
lines 255–261) mapping to the existing `unsupported` classification.
Preserved refusal vocabulary at the three structured-input boundaries:

- `reference_unsupported`
- `selection_unsupported`
- `release_metadata_unsupported`

The controlled terminal disposition is a refusal at `validating`. Group L
coverage verifies dictionary-key coverage (unencodable keys), nested-value
coverage (unencodable nested strings), and valid multibyte Unicode
compatibility. There are no ignored encoding errors, no replacement
characters, no surrogate-pass bypass, no silent normalization, and no
broad exception handler.

## 15. Group L permanent regression contribution

Group L (`da6321e`) added 15 permanent cases; integration collection
after Group L is 101. All actual collected node IDs:

| Case | Coverage |
|---|---|
| `test_l01_q1_eq_admission_selection_refused` | metaclass-equality admission at selection boundary |
| `test_l02_q1_eq_admission_metadata_refused` | metaclass-equality admission at metadata boundary |
| `test_l03_q1_eq_admission_nested_metadata_refused` | nested metadata admission boundary |
| `test_l04_q1_eq_admission_reference_root_refused` | reference-root admission boundary |
| `test_l05_q1_eq_admission_nested_reference_refused` | nested reference admission boundary |
| `test_l06_q1_raising_metaclass_eq_never_executes` | raising metaclass `__eq__` never executes |
| `test_l07_q1_deepcopy_dispatch_substitution_prevented` | deep-copy dispatch substitution prevented |
| `test_l08_q1_stateful_traversal_substitution_prevented` | stateful traversal substitution prevented |
| `test_l09_q3_surrogate_reference_value_refused` | unpaired surrogate at reference boundary |
| `test_l10_q3_surrogate_selection_value_refused` | unpaired surrogate at selection boundary |
| `test_l11_q3_surrogate_metadata_value_refused` | unpaired surrogate at metadata boundary |
| `test_l12_q3_surrogate_dict_key_refused` | unencodable dictionary keys |
| `test_l13_q3_nested_surrogate_refused` | nested unencodable strings |
| `test_l14_q3_valid_multibyte_unicode_accepted` | valid multibyte Unicode accepted |
| `test_l15_genuine_integration_unchanged` | genuine acquisition-to-installation integration preserved |

Coverage honesty note: the Group L assertions are refused-at-`validating`
results with absent acquisition/installation sub-envelopes. Guarantees
such as "no transport or acquisition invocation occurs" are established
through source inspection of the early-refusal path — not by independent
transport instrumentation inside every Group L test. Direct test
observations and source-inspection guarantees are distinguished
accordingly; no production or test changes were made for this
documentation.

## 16. Final integration regression composition

| Contribution | Cases |
|---|---|
| Original implementation (`e35bc7f`) | 55 |
| H1–H6 hardening (`cc5ab0d`) | +16 |
| Group K F2 correction (`0683392`) | +15 |
| Group L Q1/Q3 correction (`da6321e`) | +15 |
| **Total permanent integration cases** | **101** |

All collected case identities were verified by collection. No accepted
case was removed, renamed, weakened or newly skipped. Repeated
executions do not count as additional permanent cases, and overlapping
focused batches are not summed as unique protected membership.

## 17. Resource-accounting policy

The ratified numerical representation-accounting policy:

- Selection bounded input: 16 MiB (`_MAX_META_BYTES`).
- Release metadata bounded input: 16 MiB (`_MAX_META_BYTES`).
- Reference structural pre-walk: 8 MiB (`_MAX_REF_STRUCT_BYTES`).
- Combined accounted representation ceiling: **40 MiB**, with
  independent per-input budgets preserved.

Existing accounting preserved: node bound (`_MAX_META_NODES = 65536`),
depth bound (`_MAX_META_DEPTH = 48`), per-string bound
(`_MAX_META_STRING = 1 MiB`), cycle detection, scalar cost
(`_SCALAR_COST = 32`), container cost (`_CONTAINER_COST = 16`), and
repeated-reference accounting.

The bounded subset is a subset of upstream contract-valid inputs —
complete upstream compatibility is not claimed — and the accounted
budget is not a maximum process-memory or RSS guarantee.

## 18. Worklist-bound reporting history and qualifications

Reporting history preserved:

- The original "approximately twice the node limit" worklist estimate
  was withdrawn.
- A subsequent ~4.3-billion-entry estimate was superseded as overly
  loose.
- Final depth-based conservative estimate: approximately **6.29 million
  pending entries**, derived as ≤ `_MAX_META_DEPTH` (48) ×
  (2·`_MAX_META_NODES` + 1) ≈ 6.29M — pending siblings only along the
  ≤48-deep active DFS path, under the reported depth and
  dictionary-expansion interpretation.

Qualifications preserved: the precise constant depends on root-depth
convention, active-container count, depth-check timing and exit-marker
bookkeeping; the estimate is not described as a tight reachable maximum.
These categories are distinguished: accounted representation; auxiliary
traversal worklist; temporary UTF-8 encoding allocation; caller-owned
physical input; and operation-owned snapshot allocation. Repeated
references and aliasing may decouple physical object count from pending
traversal entries, and the accounted representation budget is not a
byte-for-byte upper bound on actual Python deep-copy allocations.

These are documentation-precision qualifications only — no
resource-accounting implementation changes or redesign were made.

## 19. Final A1–A6 acceptance matrix

| Check | Disposition |
|---|---|
| A1 — exact-identity admission | PASS |
| A2 — controlled UTF-8 encoding refusal | PASS |
| A3 — permanent Group L coverage | PASS |
| A4 — worklist-bound reconciliation | PASS WITH DOCUMENTED LIMITATION (§18) |
| A5 — exact CI tested-tree identity | PASS |
| A6 — historical evidence fingerprints | PASS |
| Float-branch enumeration | RESOLVED REPORTING DISCREPANCY |
| Final Gate 7 | PASS |

Final technical acceptance stands at
`da6321ed650db073ace45b53946ad0291645a61a`. Accepted implementation
findings are not reopened by this document.

## 20. Canonical H1–H6 acceptance

| Item | Final disposition |
|---|---|
| H1 — operation-owned reference custody | Accepted |
| H2 — bounded structured-input validation and snapshot custody | Accepted (supported exact built-in types only, post-Q1) |
| H3 — exact module/symbol isolation | Accepted |
| H4 — cross-process contention and terminal dispositions | Accepted with documented narrower cross-process scope (F4) |
| H5 — stable roots and early unsafe-overlap refusal | Accepted |
| H6 — accurate V4 mapping | Accepted (canonical mapping §5.3) |

Canonical IR1–IR5 acceptance per §5.3, evidenced by the cited source and
regression coverage. The five non-activation declarations are not a
substitute for the V4 requirement mapping.

## 21. Alternative D architecture and V4 limitations

The accepted controlled integration architecture, as implemented:

- Exact synthetic authority type required (`SyntheticAcquisitionAuthority`);
  subclass and duck-typed authorities refused.
- The identical supplied authority instance is associated to the
  operation — the same supplied synthetic authority context.
- The supplied revocation snapshot is immutable for the operation.
- Genuine acquisition executes the real `racq:v0` code path.
- Internal handoff evidence binds the acquisition identity to the
  operation (in-process only).
- The exact acquisition permit is reconstructed and the same-context
  authorization requery is re-executed before installation.
- Installation integrity is independently verified (expected managed
  member inventory recomputed).
- Publication dispositions are accurate: confirmed, idempotent, refused,
  failed, cancelled and uncertain outcomes propagated honestly.

Remaining V4 limitations (accepted, not resolved):

- Authenticated authority issuance: unestablished.
- Independent authenticated reauthorization: unestablished.
- Durable provenance: unestablished.
- Standalone installation-envelope fabricability: remains an accepted
  synthetic limitation (DEC-13).
- Digest consistency is not authenticity.

The coordinator is not an arbitrary-Python security sandbox; complete
hostile concurrent-mutation resistance, protection against arbitrary
hostile in-process execution, and production tamper resistance are not
claimed.

## 22. Publication and reconciliation semantics

Preserved and documented:

- Original acquisition and installation sub-envelopes are attached
  verbatim to the coordinator result.
- Refused, failed, cancelled and uncertain outcomes are propagated with
  accurate terminal dispositions.
- Confirmed and idempotent publication semantics; historical confirmed
  publication reported alongside current integrity degradation
  (`test_i46` family).
- Physical rename is distinct from logical publication confirmation.
- Coordinator reporting faults must not downgrade a confirmed
  publication (`test_i47`, `test_i48`).
- Installation N1/N2/N3 hardening and R7-BR bounded metadata reads are
  inherited and preserved.
- Reconciliation is observational: no automatic adoption, no automatic
  repair, no automatic deletion, no restart recovery.

Synthetic publication is distinct from production installation
publication.

## 23. Non-activation declarations

Every envelope preserves:

- `production_trust: false`
- `execution_eligible: false`
- `operational_qualification: "unestablished"`
- `trusted_enrollment: "unestablished"`
- `installation_publication: "not_performed"`

No real provider calls, no API expenditure, no real runtime acquisition,
no production publication, no AI runtime execution, no trusted
enrollment, and no production activation occurred or is enabled.

## 24. Final focused verification evidence

- Integration: 101/101.
- Acquisition: 194/194.
- Installation: 166/166.
- Runtime family: 791 passed, 1 skipped.
- Protected U-5d-0b/U-5c family: 791 passed, 2 skipped.
- RR-01/RR-02/RR-03 applicable focused batches: green.
- Group L: five consecutive runs, 15/15 each.
- Ruff clean on the authorized implementation files.
- `git diff --check` clean.
- Seven inherited `test_m11.py` Ruff violations unchanged (accepted
  disposition).

Overlapping focused batches are not summed as unique membership.

## 25. Final immutable local regression evidence

- Commit: `da6321ed650db073ace45b53946ad0291645a61a`
- Tree: `e04ff520a17a64a4edbe6807e5063e8d08738440`
- Environment: approved Windows environment; Python 3.14.7; pytest
  9.2.0; approved manifest-pinned FFmpeg n9.0.2; existing backend
  virtual environment.
- Result: 4126 collected; 4112 passed; 14 approved skips; zero failures;
  zero errors; zero teardown errors; exit 0; duration 34 minutes
  49 seconds. Identical start/end commit and tree.
- Evidence log: `regression-da6321e.log`, SHA-256
  `8f49f09ce003e3dfae801d73d728f97637e36383cc07f040633f715fbad8fa7d`.

## 26. Final exact-head PR CI evidence

CI run `46425387565` — event `pull_request`, attempt 1, success.

- Actual synthetic merge checkout:
  `33c0e9d6c875a9e78dcc3fecdffff3b105d84103`, parents
  `e787f105e4a3df6ea72c75c81d1d909296a3d7b5` +
  `da6321ed650db073ace45b53946ad0291645a61a`.
- Tested tree `e04ff520a17a64a4edbe6807e5063e8d08738440` — exact
  authored/tested tree equivalence.
- Both backend jobs: 4126 collected, 4116 passed, 10 skipped, zero
  failures/errors/teardown.
- Executed jobs: changes `141870888383`; backend Python 3.12
  `141870978790`; backend Python 3.14 `141870978776`.
- Path-filtered skipped jobs (reported as skipped, not executed):
  frontend `141870980941`; tauri-check `141870981330`; package
  `141870981438`.

## 27. PR #205 exact-head merge evidence

- PR #205; authorized head
  `da6321ed650db073ace45b53946ad0291645a61a`; merge strategy: merge
  commit.
- Merge timestamp: `2026-11-30T14:30:28Z`.
- Merge commit: `0c63d1db9c46078863eabd4f74e7dac5319b7dc1`.
- First parent: `e787f105e4a3df6ea72c75c81d1d909296a3d7b5`.
- Second parent: `da6321ed650db073ace45b53946ad0291645a61a`.
- Merged tree: `e04ff520a17a64a4edbe6807e5063e8d08738440`.
- Exact first-parent implementation diff: three files, +3061/−6.
- PR merged and closed; feature branch retained; no protection bypass or
  history rewrite.

## 28. Fresh merged-main verification evidence

CI run `46439727309` — event `push`, attempt 1, success; exact accepted
main checkout `0c63d1db`; exact tested tree `e04ff520`.

All six jobs executed and succeeded:

| Job | Job ID |
|---|---|
| changes | `141921186382` |
| frontend | `141921284166` |
| tauri-check | `141921284268` |
| package | `141921284210` |
| backend Python 3.12 | `141921284167` |
| backend Python 3.14 | `141921284218` |

Both backend jobs: 4126 collected, 4116 passed, 10 approved skips, zero
failures/errors/teardown. No skipped CI jobs in this run.

## 29. Final implementation blob preservation

| File | Blob |
|---|---|
| `backend/app/domain/runtime_integration.py` | `59833e49f28ccc7c3a501361371b0934a0129607` |
| `backend/tests/test_runtime_integration_u5d0b3b4.py` | `7a7ea5553ac3834f4e67f8914c6b2f990faf34b7` |
| `backend/tests/test_runtime_acquisition_u5d0b3b2.py` | `4ab871e728b83d1c2776962b938245cde6f5cf85` |
| `backend/tests/test_model_import.py` (RR-03) | `9355a32de34f87d208ffa7da4341465779b3cd8c` |

All implementation and test blobs remain unchanged throughout this
documentation milestone.

## 30. Historical failure and evidence preservation

- Original failed local regression preserved: 4080 collected, 4065
  passed, 14 skipped, one failed
  (`test_model_import.py::test_unknown_format_refused`).
- Historical failed CI `46213955568` preserved, not reclassified.
- Previous successful CI `46392569974` preserved.
- Historical synthetic merge `334720f0b95c10a44fbc23268bb7e645acbc5d10`
  preserved.
- Blocked acceptance disposition at `0683392` preserved as blocked —
  subsequent corrections are documented without retroactively rewriting
  earlier results.

Regression logs and SHA-256:

| Log | SHA-256 |
|---|---|
| `regression-0683392.log` | `1cf9354dbad6e5e02c6f66a6a7b00bca1b0d021e60567075574dfa3c28b51e80` |
| `regression-7e650db.log` | `1b9e02d653113bc12c6eb4d2b3e9c0fa5b4214f2cf070d99f02be2dd8cb26625` |
| `regression-2a6d9a8.log` | `4ef50a435029f9befb341f44ff30f65bba553737ece0fd47337f58f0fa53e39b` |
| `regression-da6321e.log` | `8f49f09ce003e3dfae801d73d728f97637e36383cc07f040633f715fbad8fa7d` |

## 31. Historical evidence fingerprints

Established 14-file fingerprints (untracked artifacts under
`docs/{a8,c1,c2}-evidence/` only):

- Content-hash multiset fingerprint:
  `586785c5d8cdb830bbf7e91e049b7203b03b117bf2074d00b78cc7f7d4ee79a1`
- Path-bound fingerprint:
  `314212c77afd82c63d0dc55bfd15ef31f48bf802b40f2eb95620bef956167f14`

Both were computed with the established deterministic procedures
(multiset: SHA-256 of the 14 sorted per-file hex digests joined by
newlines; path-bound: SHA-256 of `sha256sum`-format `hash *path` lines,
path-sorted). All 14 individual path-bound hashes verified. The three
pre-existing untracked pre-n3 fixture paths are preserved. Timestamps
and file presence are not substituted for content verification, and no
claim of historical byte identity predates the original fingerprinting.

## 32. Contract and migration preservation

Preserved and verified unchanged:

- Contracts: `rref:v0`, `racq:v0`, `rgen:v0`, `rtq:v1`, `lcfg:v1`,
  `hwid:nv/v1`, `execbind:v1`.
- `identity_cached()`, `evidence_cached()`, and the ten fingerprints.
- Migration head `0030_u4`; canonical identity semantics; namespace
  isolation; root leases; component locking; publication semantics;
  reconciliation semantics.
- RR-01/RR-02/RR-03 corrections; GOV-01 contributor guidance; ruleset
  `26991619`.

No new public contract, persistence, registry connection or execution
connection was introduced.

## 33. Protected baseline accounting

Effective protected baseline: **1669**, composed of:

- Original protected baseline: 1308.
- β3-B3.2 acquisition: +194.
- RR-01: +1.
- RR-02: +0.
- β3-B3.3 installation: +166.

New contributions recorded here:

- β3-B3.4 controlled integration: **+101**.
- RR-03: **+0**.

Proposed post-closure protected baseline: **1770**. Combined backend
collection: 4126.

The effective protected baseline remains 1669 during this documentation
preparation and draft-PR verification. The proposed 1770 baseline is
recorded explicitly conditional on separate owner merge authorization
and successful merged-main verification. The baseline is a documented
acceptance policy, not an executable manifest. G3 remains held.

## 34. G1 governance status

Established repository protection evidence preserved:

- Active ruleset `26991619`.
- Existing required CI contexts, pull-request protection, branch
  deletion and non-fast-forward protections.
- No new configured bypass authorization.

Remaining governance hardening decisions are distinct from existing
active protections and remain open. G1 remains held pending separate
owner disposition; this documentation modified no ruleset, approvals,
branch protection or permissions.

## 35. G3 regression governance status

- The protected baseline currently represents documented policy; no
  executable stable test-membership manifest has been established.
- Approved platform skip dispositions remain applicable.
- Stable node-ID membership, actual CI disposition verification and
  semantic-weakening review remain future governance obligations.

No executable manifest was created; test selection, skip policy and CI
are unchanged. G3 remains held pending separate owner disposition.

## 36. Remaining architecture and development holds

Preserved unchanged — each requires separate explicit owner
authorization:

- β3-B4 — explicit reference enrollment.
- β3-C — qualification harness.
- β3-D — actual qualification.
- β3-E — review and closure.
- M4.1 first real inference.
- C4 — all 47 human checks.
- C5.
- DeepSeek B2b live validation.
- G1 and G3 governance work.
- RR-04.

All owner authorization gates are preserved. Live provider, credential,
budget and safety boundaries are preserved. Development approval is not
authorization for real provider calls or spending.

## 37. Closure effectiveness and owner approval gates

This document records technical completion only. Formal closure of
β3-B3.4 and RR-03 — and promotion of the effective protected baseline
from 1669 to the proposed 1770 — become effective only after all of the
following, under separate owner authorization:

1. Owner acceptance of this closeout documentation.
2. Conditional exact-head merge of the documentation PR.
3. Fresh merged-main CI verification (all six jobs executed and
   successful).
4. Owner declaration of formal closure and baseline promotion.

Until those gates pass: the effective protected baseline remains 1669;
β3-B3.4 and RR-03 remain technically complete, merged and verified but
not formally closed; all held milestones remain held; and no subsequent
development milestone is initiated.
