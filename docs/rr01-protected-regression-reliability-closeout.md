# RR-01 closeout — Protected Backend Regression Reliability

Status: **technically accepted, merged, and verified on main** —
repository-recorded closure becomes effective upon acceptance and
merge of this documentation-only closeout PR. RR-01 is a test-only
protected-regression reliability intervention, **not** a production
feature, installation milestone, release or qualification claim.

## 1. Milestone purpose

Two (later three) protected backend regression tests intermittently
failed for reasons unrelated to the code under test — they blocked
exact-head CI acceptance of the unrelated U-5d-0b β3-B3.3 installation
foundation and the full local regression gate. RR-01 corrected the
test-isolation and timing defects deterministically inside an
explicitly bounded three-file test-only boundary, without touching
production source, the installation branch, or any other protected
file.

## 2. Original reliability blockers

- **B1** — `test_commit_evidence_u5c1b.py::test_ep_never_live_collects`:
  armed a raising `psutil.virtual_memory` monkeypatch on the shared
  module object while the WorkerPool monitor's 1 Hz tick legitimately
  calls the same function (`WorkerPool._monitor_loop` →
  `ResidencyRegistry.under_pressure` → `_ram_free` →
  `psutil.virtual_memory`, main.py:172 wiring). A tick landing inside
  the armed window fired `AssertionError("psutil in request path")`
  during fixture teardown — CI teardown error, reproduced 2/2 on the
  installation head's backend-3.12 job (run `46171707442`, jobs
  `141061429550` / `141076110622`).
- **B2** — `test_m11.py::test_cancel_queued_job`: read job status once
  then asserted HTTP 200 on cancel; a fast job could reach a terminal
  state between the read and the POST, returning the contract-correct
  409 (terminal jobs conflict) that the test didn't accept — one
  full-suite local failure.
- **B3** (evidenced during RR-01 acceptance) —
  `test_pipelineplan_u5c2b.py::test_c2_psutil_interceptor_is_pool_monitor`:
  assumed a monitor tick lands inside a fixed 1.6 s observation
  window; under full-suite load the portal-loop tick can be delayed
  past the window → `calls == []` — one provisioned full-suite local
  failure.

## 3. Accepted implementation scope

- Exactly three authorized test files:
  `backend/tests/test_commit_evidence_u5c1b.py`,
  `backend/tests/test_m11.py`,
  `backend/tests/test_pipelineplan_u5c2b.py`.
- Two implementation commits: original `9358aae` (+57/−19, two files)
  and B3 correction `9d07e1e` (+12/−3, one file). Aggregate +69/−22.
- Zero production source, dependency, migration, configuration, CI,
  acquisition or installation changes.

## 4. B1 correction

`test_ep_never_live_collects` now isolates the residency registry's
`_ram_free` callback to the sanctioned roomy value **before** arming
the shared `psutil.virtual_memory` raiser — atomically inside
`pool._lock`, the same `asyncio.Lock` the monitor holds while
pressure-checking (pool.py:187/205), applied via
`client.portal.call(...)`. A tick either finished before lock
acquisition (pre-raiser, benign) or runs after and observes the
isolated callback — the in-flight interleaving is excluded by mutual
exclusion, not timing. The module-level raiser remains armed for every
request-path caller; the monitor's pressure logic still executes;
monkeypatch restoration ordering (raiser before callback) is
deterministically safe; no production behavior changed.

Permanent regression added:
`test_ep_raiser_isolates_background_pressure_check` — establishes that
legitimate registry pressure checking (`under_pressure()`, the exact
production call) succeeds while the prohibited direct-collection
raiser remains armed, and that a direct `psutil.virtual_memory()` call
still raises. Deterministic, timing-free. This is a test-isolation
proof only — not a comprehensive hardware-monitoring or concurrency
proof.

## 5. B2 correction

`test_cancel_queued_job` now installs a test-local dispatch hold
(`monkeypatch.setattr(engine, "_claim_next", lambda: None)`)
**before** the job is created, so `_run_loop` can never claim it —
the job is durable-queued when the API cancel lands. Assertions are
strict: durable `queued` before POST; HTTP 200;
`json()["status"] == "cancelled"`; durable `cancelled`,
`cancel_requested`, `completed_at`, and the
`"cancelled before it started"` message. Running-cancel coverage
(`test_cancel_export_mid_run`) and terminal-conflict coverage
(`test_cancel_terminal_job_conflict`) are unchanged; production
cancellation semantics are unchanged.

The `backup.export` job used in this test does **not** create a spend
hold (`spend.admit` is only invoked on costed spend-command and
live-transport paths); `request_cancel`'s queued branch still invokes
`_spend.release` unconditionally as a safe no-op. Dedicated
queued-job-with-spend-hold release coverage remains an accepted
nonblocking possible future improvement — the corrected test does not
directly verify release of a real spend hold.

## 6. B3 correction

`test_c2_psutil_interceptor_is_pool_monitor` replaced the fixed 1.6 s
`time.sleep` observation window (nominal monitor interval 1.0 s) with
a caller-attributed `threading.Event`: the interceptor records every
call with its stack and sets the event **only** when the captured
stack contains `under_pressure` or `_monitor_loop`, so an unrelated
psutil invocation cannot satisfy the wait. `observed.wait(timeout=10.0)`
runs on the test thread — never blocking the portal loop — returns
promptly on the real tick, and fails explicitly at the bound. Original
assertions (non-empty calls, monitor frames present, no request-path
frames) are preserved verbatim; actual monitor execution is still
required; no production scheduling changed; no additional collected
case.

Observed failure vs hypothesized interleaving: the empty-call-list
failure was observed once under suite load; the delayed-scheduling
explanation is source-established (the window assumed timely
scheduling), not a reproduced production defect. Accepted bounded
limitation: the monitor must still be scheduled within the finite
10 s timeout — no unconditional scheduling guarantee is claimed.

## 7. Protected test-objective preservation

- `test_ep_never_live_collects`: all four request-path collection
  raisers and the request/200 assertions unchanged — objective
  preserved, ordering hardened.
- `test_cancel_queued_job`: nondeterministic fallback branch removed;
  strict queued-cancel now asserted through the real API — objective
  preserved and strengthened.
- `test_c2_psutil_interceptor_is_pool_monitor`: all original
  assertions retained; positive observation requirement retained —
  objective preserved, timing assumption removed.
- No test removed, no skip or deselection added, collection +1
  (one new permanent regression case).

## 8. Implementation ancestry

| Stage | Commit / identity |
|---|---|
| Accepted base | `cf7672f2d80a617b643b201104a8d781558ee185` (tree `cf085aa3…`) |
| B1+B2 implementation | `9358aae5fd8c8ff2c17c572b3c830d17958c0855` (tree `d8b8de98…`) |
| B3 correction | `9d07e1ee58468abf95d89aebf278703389b00615` (tree `84486420…`) |
| PR #200 merge | `9ed759e839a3a46abfde9a96fccb5e4b23146557`, merged 2026-11-29T00:35:29Z, merge-commit method, first parent `cf7672f`, second parent `9d07e1e`, merged tree `84486420…` (byte-identical to the authorized head tree) |

Both implementation commits remain in merged-main ancestry. The
accepted RR-01 implementation is `9d07e1e`; the new accepted-main
checkpoint is `9ed759e`.

## 9. Exact changed-file boundary

Aggregate vs `cf7672f`: exactly the three test files in §3, +69/−22.
No production source, migrations, dependencies, configuration, CI
workflows, documentation (beyond this record), acquisition or
installation files were changed.

## 10. Historical verification failures — preserved

- Installation-head CI `46171707442`: backend-3.12 jobs
  `141061429550` (attempt 1) and `141076110622` (attempt 2) — both
  failed with the B1 background-psutil teardown assertion
  (4008p/10s/1 error). Recorded as failures.
- Initial RR-01 full local regression (unprovisioned worktree):
  3859 collected, 3844 passed, 14 skipped, 1 failed —
  `test_m4_0_1::test_bundled_binary_resolves_and_is_lgpl` fell back to
  PATH because the git-ignored `backend/vendor/ffmpeg` bundle was
  absent from the fresh worktree.
- Properly provisioned intermediate regression on `9358aae`:
  3859 collected, 3844 passed, 14 skipped, 1 failed — the B3
  monitor-observation window failure.

No historical failed run is reclassified as successful.

## 11. E1 environment disposition

Expected bundled location `backend/vendor/ffmpeg/bin`
(binaries.py:31); tracked `ffmpeg-manifest.json` pins the approved
`n9.0.2` `win64-lgpl-shared-9.0` build (archive sha256
`b0981aea…`). The worktree vendor directory was restored byte-for-byte
from the existing approved main-checkout vendor files — no download,
no tracked or dependency change; `test_m4_0_1` then passed 21/21 with
`source == "bundled"`.

## 12. E2 acquisition collection reconciliation

`test_runtime_acquisition_u5d0b3b2.py` is byte-identical on accepted
main and both RR-01 heads (diff = 0) and collects **194** cases on
both (verified `--collect-only`, 194 passed). An earlier report's
"201" was an accounting error — a combined u5c1b+u5c1a+u5c batch
count misattributed to the acquisition file. The accepted 194
collection stands; no acquisition test changed.

## 13. E3 inherited Ruff debt

Eight pre-existing violations in `test_m11.py` — F401 ×3, FURB122 ×1,
F841 ×1, I001 ×3 — committed-blob comparison showed the identical set
on accepted main and the implementation head (only line numbers
shifted by the insertion; statements unchanged). The B3-modified file
is clean on both heads. Zero new violations; debt accepted unresolved.

## 14. E4 spend-hold coverage disposition

Queued-cancellation spend-hold release is not applicable to the
backup-export job (no hold booked); `release()` is idempotent and
job-agnostic, exercised as a safe no-op by the corrected test.
Existing release coverage: `test_c2_spend.py::test_confirmed_cancel_releases`,
`test_c2_rest.py::test_user_cancel_releases_via_documented_cancel`,
reconcile paths, `test_c1_reliability.py` terminal hint. Accepted as a
nonblocking observation.

## 15. Focused regression evidence

- B3 target repeated execution: 20/20 (Python 3.14.7, Windows).
- `test_pipelineplan_u5c2b.py`: 133/133.
- `test_commit_evidence_u5c1b.py` + `test_m11.py`: 103/103.
- Applicable protected batches: 297/297.
- Protected acquisition suite: 194/194.
- Prior monitor-specific batch: 16/16.
- Corrected FFmpeg suite: 21/21.

Overlapping executions are not summed as unique coverage. Local
Python 3.12 repeated execution was not established; successful CI
Python 3.12 constitutes the accepted compatibility evidence.

## 16. Final full local regression evidence

Commit `9d07e1e`, Python 3.14.7, Windows, provisioned environment:
**3859 collected, 3845 passed, 14 skipped, 0 failed, 0 errors,
0 teardown errors** (2475 s). FFmpeg, B1, B2 and B3 tests all passed
inside the complete regression.

## 17. Pre-merge CI evidence

Run `46202560873` attempt 1, pull_request on PR #200, head `9d07e1e`.
Jobs checked out merge-ref `76e676a` whose tree `84486420…` is
byte-identical to the authorized head tree. changes `141157841419`
success; backend 3.14 `141157883792` success (3849p/10s/0f/0e);
backend 3.12 `141157883800` success (3849p/10s/0f/0e — the backend
that failed B1 twice on the installation head); frontend, tauri-check
and package path-filter skipped.

## 18. Exact-head merge evidence

`gh pr merge 200 --merge --match-head-commit 9d07e1e…` → merge commit
`9ed759e`, 2026-11-29T00:35:29Z, parents `cf7672f` + `9d07e1e`, tree
`84486420…` = authorized tree; merge diff vs first parent = exactly
the three authorized test files. No squash, rebase, admin or
auto-merge; branch retained.

## 19. Merged-main identity

New accepted main `9ed759e…`, tree `84486420…`; both RR-01 commits in
ancestry; production source byte-identical to previous accepted main;
collection 3859.

## 20. Merged-main CI evidence

Run `46207118726` attempt 1 (push event on `9ed759e`) — **all six jobs
executed successfully**: changes `141172252201`, frontend
`141172332480`, tauri-check `141172332459`, package `141172332415`,
backend 3.14 `141172332419` (3849p/10s/0f/0e), backend 3.12
`141172332416` (3849p/10s/0f/0e). Executed, not skipped; package
success is not installer qualification. No required-check bypass or
administrator override was used.

## 21. Protected regression baseline promotion record

Previous official protected baseline: **1502**. RR-01 added exactly one
new permanent protected regression:
`backend/tests/test_commit_evidence_u5c1b.py::test_ep_raiser_isolates_background_pressure_check`.

Proposed new protected baseline: **1503** — effective only upon
acceptance and merge of this closeout documentation and successful
merged-main verification; until then the official baseline remains
1502. Corrected existing tests are not double-counted; overlapping
focused executions are not summed; protected acquisition collection
remains 194; backend collection remains 3859. The proposed combined
baseline before R7-BR (1663) is not effective. Protected-baseline
enforcement remains an acceptance policy, not automated executable
enforcement; G3 implementation remains held.

## 22. Existing contract preservation

rref:v0, racq:v0, rtq:v1, lcfg:v1, hwid:nv/v1, execbind:v1,
`identity_cached()`, `evidence_cached()`, all ten fingerprints,
canonical acquisition identity, canonical rgen:v0 generation identity,
migration `0030_u4`, existing cancellation semantics, request-path
hardware-collection restrictions, and background resource-monitoring
behavior are all preserved unchanged.

## 23. Production non-activation

RR-01 introduces no production activation: no real runtime
acquisition, production installation publication, runtime execution,
trusted enrollment, live provider calls or API expenditure occurred.
The installation foundation remains non-production and is not
characterized as production-qualified by this milestone.

## 24. Accepted bounded limitations

- B3 event-based observation still requires the monitor to be
  scheduled within the bounded 10 s timeout.
- Eight inherited Ruff violations in `test_m11.py` remain accepted
  unresolved debt.
- Dedicated queued-spend-hold release coverage remains an accepted
  nonblocking improvement opportunity.
- Local Python 3.12 repeated execution not established; CI Python 3.12
  is the accepted compatibility evidence.

## 25. PR #199 preservation

Installation branch `feat/u5d0b-beta3b3-3-installation-foundation`
remains untouched: head `ecd18da…`, three implementation commits,
aggregate diff = the two authorized installation files, collection
160/4018, PR #199 open/draft/unmerged. Its original base `cf7672f` is
distinct from the new accepted main `9ed759e`; controlled integration
requires separate owner authorization.

## 26. Remaining installation defect

**R7-BR — unbounded metadata reading in `_path_association()`**
(`backend/app/domain/runtime_installation.py`): a size-mismatched or
swollen object is read fully before comparison (`path.read_bytes()`),
with no early bound against the expected record length and no
`_MAX_METADATA_BYTES` enforcement. Pending requirements (separate
authorization): early oversized-metadata refusal; an explicitly
bounded actual read (at most expected record length plus one detection
byte); opened-handle identity association; oversized-object and
mid-read-growth detection; preservation of foreign/ambiguous objects
and all accepted N1/N2/N3 invariants. Not implemented under RR-01.

## 27. Subsequent owner approval gates

1. RR-01 formal closeout merge and merged-main verification.
2. Effective protected baseline promotion to 1503.
3. Separately authorized R7-BR correction.
4. Controlled integration of accepted main into PR #199.
5. Combined regression and exact-head CI verification.
6. β3-B3.3 final acceptance and merge.
7. β3-B3.3 formal documentation closure.

None of these steps are executed by this document.

## 28. Formal closure conditions

Closure of RR-01 becomes effective only when: (a) this documentation
PR is accepted and merged at exact head; (b) merged-main CI verifies
successfully; (c) the protected baseline promotion is recorded
effective. Until then RR-01 is technically accepted and merged but
not formally closed in repository documentation.
