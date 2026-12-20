## REHP-1B-H3-II — governed CI-operation custody (ECG-R50/R51/R52)

Immutable candidate `40863037f89ee03483e848b09278468d5b543f46` (parent `6feb456`, exact-head). **Draft — do not merge; formal acceptance is owner-gated.**

### Exact change boundary (5 files, +1766/−0)

- `backend/governance/ci_association.py` — NEW (~1044 lines): create-only binding / submission-marker / outcome / artifact-occurrence / late-association records under `ci_custody/<root>/<ns>/`; `CI_OPS_BOUND=4`, `CI_CUSTODY_HEADROOM=1,835,008`, `CI_DOMAIN_CAP=7,405,568`
- `backend/governance/temporal.py` — NEW: temporal envelope, cross-domain/unknown-uncertainty ordering refusal
- `backend/governance/lineage.py` — +64 purely additive (`ci_eligibility` dirs/loaders only, 0 deletions)
- `backend/tests/test_governance_ci_association.py` — NEW, 26 tests
- `backend/tests/test_governance_temporal.py` — NEW, 7 tests

**33 new regression identities; collection 4,846 → 4,879 (0 missing, +33 exact).**

### Normative requirement mapping

- ECG-R50 durable recovery binding: `publish_binding` (root.lock → prechecks → eligibility consume → ns.lock → open-obligation/capacity gate → create-only publish)
- ECG-R51 outcome custody: `publish_outcome` (ns.lock only, deterministic `classify_outcome`, claimed status must not contradict observation)
- ECG-R52 inherited eligibility: `grant_ci_eligibility` + single-use consumption marker (fail-closed; interrupted consumption stays consumed, no refund)
- F103–F109: marker commit is the controlling linearization under root.lock+ns.lock; durable capacity obligations via committed bindings; `ecg-association/v1` marker schema (no new family); jobs bound 16 both directions; accepted/promoted require independent authority source

### Capacity derivation (DEC-787 ratified, candidate-specific)

`4 × 1,835,008 = 7,340,032; +65,536 = 7,405,568`. Source-enforced: ops ≤4 (`open_ops >= CI_OPS_BOUND` refuse); per-op remaining = headroom − committed (`_committed_bytes_for`); multiplicity ≤27/op hard-bounded (binding+marker+outcome+≤8 artifact+≤16 late, each ≤65,536, create-only); invariant `usage + open_remaining ≤ cap` — any in-flight temp is covered by its own op's always-≥65,536 remaining → max simultaneous physical bytes = 7,143,425 ≤ cap. Lock file = exactly 1 byte; temps ≤65,536, ≤1 live (all publication serialized under `ns.lock`), hard-link publish (`os.link`) = one physical copy. Dir entries ≤1024 (fail-closed). Interrupted publication may orphan ≤65,536 per interruption — counted honestly by accounting; fail-closed at entry bound (disclosed physical-tail limitation). **Logical isolation only — no OS disk quota; shared filesystem exhaustion affects both classes.**

### Cooperative enforcement boundary

Records are evaluator inputs only. The module publishes records and checks authority (stops/revocations/expiry/eligibility/capability/unresolved obligations) inside locks; **actual external initiation is caller-side and deliberately outside all locks** — no external-enforcement, process-spawn or network claim.

### Engineering history (full disclosure)

- **E1**: 148/149 — `test_nci16` caught a capacity double-count (committed open-op bytes counted twice; projected 7,351,228 > 7,340,032). **One** authorized correction batch, one file, three edits: `CI_DOMAIN_CAP` +65,536 (lock/temp slot), `+_committed_bytes_for`, corrected `projected` formula. The corrected cap was a deviation from the stage-P frozen value — disclosed contemporaneously; **owner ratified DEC-787 for this candidate only; original authorization ambiguity preserved (DEC-788)**.
- **E2**: 149/149. Candidate committed 18s after successful E2.
- **Formal A–E**: A=4,879 collected; B=149/149; C=97/97; D=87/87; E×4 verifier invocations all exit 0 (protected projection O=E=2,190).
- **Formal F**: 4,861 passed / 17 skipped / **1 failed** — `tests/test_n1e_perf.py::test_detail_endpoint_1000_clips` measured 2.0798s vs strict 2.0s. Preserved without successful-verification credit; causation **unestablished** (history: ~60 retained occurrences, 58 pass + 2 fail inside the PR-220 mass-failure incident, uninformative about the threshold).
- **F-R1** (one authorized full-suite rerun, new evidence dest): **4,862 passed / 17 skipped / 0 failed / exit 0** / 2,244.40s; perf test passed (duration not emitted — recorded unavailable; no rerun). Original causation remains unestablished.
- **F117 (disclosed)**: F-R1 was exercised while capacity ratification was still pending and the dependency mismatch was disclosed — a recovery-gate interpretation discrepancy, preserved and covered only by bounded owner exception; no retroactive compliance claim.

### Local environment disclosure (F116/F119, bounded exception DEC-790)

Repository pin `opentelemetry-api==1.45.3`; the local venv runs **1.45.2** (installed 2026-11-08, unchanged since — before all REHP work). All local engineering/Formal evidence incl. F-R1 is from that actual environment; the local env is **not** described as pin-conformant. CI installs the exact pin via `pip install -e ".[dev]"` (verified 1.45.3 in merged-main logs). This is a candidate-specific bounded exception, not exact dependency reproducibility.

### Evidence

Reconciliation + F-R1 evidence: `backend/governance-evidence/rehp1bh3-ii-r1/` (custody manifest `82b45f9d…`, 19 entries, independently verified) and `…/rehp1bh3-ii-r2/` (gate0a + stage-r2 dispositions). Original failed-F canonical `be9e7d37…` preserved; F-R1 canonical `ee63ea60…`.

### Non-activation

`production_trust: false`; `execution_eligible: false`; `operational_qualification/trusted_enrollment: unestablished`; `installation_publication: not_performed`. No operational adoption, actual qualification, trusted enrollment, production publication or activation claim.

Expected backend-leg results per DEC-805/806: 4,879 collected, 4,869 passed, 10 skipped, 0 failed each; protected 2,190 + all 33 new identities passing.
