"""Deterministic C5b export cancellation contract regression (R5.4).

Exercises the adapter's cancellation arbitration (`_cancel_preempts` /
`_run_supervised`) against REAL controlled subprocesses — no
monkeypatching, no sleeps for synchronization (barrier files only),
no retries. Ratified contract: a cancellation validly accepted before
terminal commitment takes precedence over a concurrent natural
subprocess exit; the natural outcome is preserved as diagnostics.
"""
import asyncio
import os
import sys
import threading
from pathlib import Path

import pytest

from sqlalchemy import select as _select

from app.adapters.base import CapabilityProfile, JobCancelled, JobHandle
from app.adapters.registry import AdapterRegistry
from app.adapters.timeline_export import TimelineExportAdapter
from app.db.models import Asset, GenerationJob, Project
from app.db.session import create_engine_for, session_factory
from app.domain.events import EventBus
from app.domain.jobs import JobEngine
from app.main import run_migrations

_adapter = TimelineExportAdapter(None, None, None)
PY = sys.executable


def _handle(tmp_path, *, flag=False):
    ev = threading.Event()
    if flag:
        ev.set()
    return JobHandle(job_id="j1", project_id="p1", request={},
                     work_dir=str(tmp_path), cancel_event=ev)


def _run_supervised(argv, handle, cleanup=None):
    return asyncio.run(
        _adapter._run_supervised(argv, handle=handle,
                                 timeout_s=30.0, cleanup=cleanup))


def _barrier_stub(exit_code, barrier):
    return [PY, "-c",
            "import os,time\n"
            f"b=r'{barrier}'\n"
            "while not os.path.exists(b): time.sleep(0.02)\n"
            f"sys.exit({exit_code})"]


def test_masked_natural_failure_yields_cancel_with_diagnostics(tmp_path):
    """REG-01: accepted cancel + natural nonzero exit -> JobCancelled,
    natural exit 7 preserved in diagnostics."""
    out = tmp_path / "out.bin"
    handle = _handle(tmp_path, flag=True)
    with pytest.raises(JobCancelled) as ei:
        _run_supervised([PY, "-c", "import sys;sys.exit(7)"], handle,
                        cleanup=lambda: out.unlink(missing_ok=True))
    assert ei.value.diagnostics["superseded_natural_exit"] == 7


def test_masked_natural_success_yields_cancel(tmp_path):
    """REG-02/C6-A: natural exit 0 does not override accepted cancel."""
    handle = _handle(tmp_path, flag=True)
    with pytest.raises(JobCancelled) as ei:
        _run_supervised([PY, "-c", "import sys;sys.exit(0)"], handle)
    assert ei.value.diagnostics["superseded_natural_exit"] == 0


def test_masked_timeout_yields_cancel(tmp_path):
    """REG-03b: flag set between result observation and arbitration."""
    ev = threading.Event()
    handle = JobHandle(job_id="j2", project_id="p1", request={},
                       work_dir=str(tmp_path), cancel_event=ev)
    r = {"cancelled": False, "exit": None, "timed_out": True,
         "output_tail": ""}
    ev.set()  # accepted after the subprocess timed out, before commit
    with pytest.raises(JobCancelled) as ei:
        TimelineExportAdapter._cancel_preempts(r, handle)
    assert ei.value.diagnostics["timed_out"] is True


def test_no_cancel_failure_returns_result(tmp_path):
    """REG-06: genuine natural failure without cancel is untouched."""
    handle = _handle(tmp_path)
    r = _run_supervised([PY, "-c", "import sys;sys.exit(7)"], handle)
    assert r["exit"] == 7 and r["cancelled"] is False


def test_no_cancel_event_passthrough(tmp_path):
    """REG-09: callers without a cancel event behave as before."""
    ev = None
    handle = JobHandle(job_id="j3", project_id="p1", request={},
                       work_dir=str(tmp_path), cancel_event=ev)
    r = _run_supervised([PY, "-c", "import sys;sys.exit(0)"], handle)
    assert r["exit"] == 0


def test_observed_cancel_raises_plain_jobcancelled(tmp_path):
    """REG-08: supervisor-observed cancel keeps the existing path —
    plain JobCancelled with no masked-exit diagnostics."""
    ev = threading.Event()
    barrier = (tmp_path / "bar").as_posix()
    handle = JobHandle(job_id="j4", project_id="p1", request={},
                       work_dir=str(tmp_path), cancel_event=ev)
    threading.Timer(0.5, ev.set).start()  # set while stub blocks
    with pytest.raises(JobCancelled) as ei:
        _run_supervised(_barrier_stub(0, barrier), handle)
    assert getattr(ei.value, "diagnostics", None) is None
    (tmp_path / "bar").write_text("x")


def test_masked_cancel_invokes_cleanup(tmp_path):
    """REG-10 surface: masked cancel runs the provided cleanup hook
    (uncommitted output is not retained)."""
    out = tmp_path / "uncommitted.mp4"
    out.write_bytes(b"x")
    handle = _handle(tmp_path, flag=True)
    with pytest.raises(JobCancelled):
        _run_supervised([PY, "-c", "import sys;sys.exit(0)"], handle,
                        cleanup=lambda: out.unlink(missing_ok=True))
    assert not out.exists()


def test_flag_unset_success_passthrough(tmp_path):
    """REG-07: ordinary successful subprocess without cancel returns."""
    handle = _handle(tmp_path)
    r = _run_supervised([PY, "-c", "import sys;sys.exit(0)"], handle)
    assert r["exit"] == 0 and r["cancelled"] is False


# ==================== R5.4.2 — engine-level terminal arbitration ========
# The identities below drive the REAL job engine (real WAL database,
# real request_cancel, real _execute path) with a deterministic stub
# adapter — threading.Event barriers place the cancellation exactly
# inside the observation-to-commit window. No sleeps, no monkeypatching.


class _GateStubAdapter:
    """Yields progress, blocks on a test-owned gate (off the event
    loop via to_thread), then yields done — letting the test deliver a
    real request_cancel precisely between the adapter's last
    observation and the engine's authoritative terminal commit."""

    def __init__(self, started, gate, *, adapter_id="ops.r542stub",
                 opt_in=True, exc_factory=None, on_unblock=None):
        self.profile = CapabilityProfile(
            adapter_id=adapter_id, display_name="R5.4.2 stub",
            adapter_kind="local", tasks=("export",))
        self.cancel_preempts_at_commit = opt_in
        self._started, self._gate = started, gate
        self._exc_factory = exc_factory
        self._on_unblock = on_unblock
        self.saw_event = None

    async def validate(self, request):
        return []

    async def run(self, handle):
        yield {"progress": 0.5, "stage": "stub-run"}
        self._started.set()
        await asyncio.to_thread(self._gate.wait)
        self.saw_event = (handle.cancel_event is not None
                          and handle.cancel_event.is_set())
        if self._on_unblock is not None:
            self._on_unblock(handle)
        if self._exc_factory is not None:
            raise self._exc_factory()
        yield {"done": True, "output": {
            "path": str(Path(handle.work_dir) / "out.mp4"),
            "kind": "video", "name": "stub.mp4"}}


def _engine(settings, stub):
    run_migrations(settings.db_url)
    reg = AdapterRegistry()
    reg.register(stub)
    return (JobEngine(session_factory(create_engine_for(settings.db_url)),
                      reg, EventBus(), settings.data_dir),
            session_factory(create_engine_for(settings.db_url)))


def _mk_job(sf, *, jid, adapter_id="ops.r542stub", status="running"):
    with sf() as s:
        if s.get(Project, "p1") is None:
            s.add(Project(id="p1", name="P"))
            s.flush()
        s.add(GenerationJob(
            id=jid, project_id="p1", adapter_id=adapter_id,
            kind="export", request_json={}, status=status,
            resumable=False, idempotency_key=f"k-{jid}"))
        s.commit()


def test_er01_cancel_accepted_in_commit_window_wins(settings):
    """ER-01/EC-04+EC-05: request_cancel landing after the adapter's
    final observation but before authoritative commitment -> the opt-in
    guarded transition loses, job ends 'cancelled', no output asset is
    published, the uncommitted output is purged, and the event
    registration lived through the window then was removed."""
    started, gate = threading.Event(), threading.Event()
    stub = _GateStubAdapter(started, gate)
    je, sf = _engine(settings, stub)
    _mk_job(sf, jid="j-er")
    work = Path(settings.data_dir) / "jobs" / "p1"
    work.mkdir(parents=True, exist_ok=True)
    orphan = work / "j-er-export.mp4"
    orphan.write_bytes(b"partial")
    t = threading.Thread(target=lambda: asyncio.run(je._execute("j-er")),
                         daemon=True)
    t.start()
    assert started.wait(30)
    assert je.request_cancel("j-er") == "cancelling"
    gate.set()
    t.join(30)
    assert not t.is_alive()
    with sf() as s:
        job = s.get(GenerationJob, "j-er")
        assert job.status == "cancelled"
        assert job.cancel_requested is True
        assert job.output_asset_id is None
        assert s.execute(_select(Asset)).scalars().all() == []
    assert stub.saw_event is True  # registration retained thru the window
    assert "j-er" not in je._cancel_events  # removed after commitment
    assert not orphan.exists()


def test_er02_committed_success_beats_late_cancel(settings):
    """ER-02/EC-08: authoritative 'succeeded' commit lands first ->
    a later request_cancel returns 'terminal' and mutates nothing."""
    started, gate = threading.Event(), threading.Event()
    stub = _GateStubAdapter(started, gate)
    je, sf = _engine(settings, stub)
    _mk_job(sf, jid="j-er")
    gate.set()
    asyncio.run(je._execute("j-er"))
    with sf() as s:
        job = s.get(GenerationJob, "j-er")
        assert job.status == "succeeded"
        assert job.output_asset_id is not None
    assert je.request_cancel("j-er") == "terminal"
    with sf() as s:
        job = s.get(GenerationJob, "j-er")
        assert job.status == "succeeded"
        assert job.output_asset_id is not None
        assert job.cancel_requested is False


def test_er03_atomic_acceptance_transitions(settings):
    """ER-03: atomic conditional acceptance — running -> 'cancelling'
    (persisted, idempotent), queued -> 'cancelled' row transition,
    terminal -> 'terminal', unknown -> 'not_found'. Acceptance is
    decided by the persisted row at UPDATE time, never a stale read."""
    je, sf = _engine(
        settings, _GateStubAdapter(threading.Event(), threading.Event()))
    _mk_job(sf, jid="j-run", status="running")
    _mk_job(sf, jid="j-q", status="queued")
    _mk_job(sf, jid="j-done", status="succeeded")
    assert je.request_cancel("j-run") == "cancelling"
    with sf() as s:
        assert s.get(GenerationJob, "j-run").cancel_requested is True
        assert s.get(GenerationJob, "j-run").status == "running"
    assert je.request_cancel("j-run") == "cancelling"  # idempotent
    assert je.request_cancel("j-q") == "cancelled"
    with sf() as s:
        j = s.get(GenerationJob, "j-q")
        assert j.status == "cancelled" and j.cancel_requested is True
    assert je.request_cancel("j-done") == "terminal"
    with sf() as s:
        assert s.get(GenerationJob, "j-done").cancel_requested is False
    assert je.request_cancel("j-nope") == "not_found"


def test_er04_non_optin_precedence_unchanged(settings):
    """ER-04: a non-opt-in adapter keeps the legacy unconditional
    terminal write — acceptance persists but does not preempt the
    commit (established shared-job semantics preserved)."""
    started, gate = threading.Event(), threading.Event()
    stub = _GateStubAdapter(started, gate, adapter_id="ops.r542plain",
                            opt_in=False)
    je, sf = _engine(settings, stub)
    _mk_job(sf, jid="j-plain", adapter_id="ops.r542plain")
    t = threading.Thread(
        target=lambda: asyncio.run(je._execute("j-plain")), daemon=True)
    t.start()
    assert started.wait(30)
    assert je.request_cancel("j-plain") == "cancelling"
    gate.set()
    t.join(30)
    assert not t.is_alive()
    with sf() as s:
        job = s.get(GenerationJob, "j-plain")
        assert job.status == "succeeded"  # legacy precedence kept
        assert job.cancel_requested is True  # acceptance still persisted
        assert job.output_asset_id is not None


# ==================== R5.4.4 — failure-terminal arbitration =============
# Ordinary failure now arbitrates atomically against persisted
# cancellation acceptance for opted-in jobs; integrity and unknown-
# materiality exceptions keep an explicit 'failed' disposition; work-dir
# residue on a cancellation path is a material cleanup failure (CL2).

from app.adapters.timeline_export import _integrity, _ordinary


def test_fr01_atomic_ordinary_failure_arbitration(settings):
    """FR-01: opted-in ordinary failures arbitrate against the persisted
    acceptance flag in the same atomic UPDATE — cancellation committed
    first wins with the underlying diagnostic retained; a committed
    failure is immutable to a later cancel; and the persisted flag — not
    the in-memory event — is the sole arbitration authority."""
    started, gate = threading.Event(), threading.Event()
    stub = _GateStubAdapter(
        started, gate,
        exc_factory=lambda: _ordinary("stub ordinary failure"))
    je, sf = _engine(settings, stub)
    _mk_job(sf, jid="j-f1a")
    t = threading.Thread(target=lambda: asyncio.run(je._execute("j-f1a")),
                         daemon=True)
    t.start()
    assert started.wait(30)
    assert je.request_cancel("j-f1a") == "cancelling"
    gate.set()
    t.join(30)
    assert not t.is_alive()
    with sf() as s:
        job = s.get(GenerationJob, "j-f1a")
        assert job.status == "cancelled"
        assert job.cancel_requested is True
        assert job.message == "cancelled"
        assert job.error.startswith("cancelled; superseded failure:")
        assert "stub ordinary failure" in job.error
        assert job.output_asset_id is None
    assert "j-f1a" not in je._cancel_events

    # failure-first: committed 'failed' is immutable to a later cancel
    started2, gate2 = threading.Event(), threading.Event()
    stub2 = _GateStubAdapter(
        started2, gate2,
        exc_factory=lambda: _ordinary("plain ordinary failure"))
    _mk_job(sf, jid="j-f1b", adapter_id="ops.r542stub")
    gate2.set()
    # re-registering under the same adapter id replaces the earlier stub
    je._registry.register(stub2)
    asyncio.run(je._execute("j-f1b"))
    with sf() as s:
        job = s.get(GenerationJob, "j-f1b")
        assert job.status == "failed"
        assert "plain ordinary failure" in job.error
        assert job.cancel_requested is False
    assert je.request_cancel("j-f1b") == "terminal"
    with sf() as s:
        job = s.get(GenerationJob, "j-f1b")
        assert job.status == "failed"
        assert job.cancel_requested is False

    # persisted authority: cancel committed while the event registration
    # is absent still wins the guarded failure transition
    started3, gate3 = threading.Event(), threading.Event()
    stub3 = _GateStubAdapter(
        started3, gate3,
        exc_factory=lambda: _ordinary("event-unset ordinary failure"))
    _mk_job(sf, jid="j-f1c", adapter_id="ops.r542stub")
    je._registry.register(stub3)
    stub3._on_unblock = lambda h: je._cancel_events.pop("j-f1c", None)
    t3 = threading.Thread(target=lambda: asyncio.run(je._execute("j-f1c")),
                          daemon=True)
    t3.start()
    assert started3.wait(30)
    assert je.request_cancel("j-f1c") == "cancelling"
    gate3.set()
    t3.join(30)
    assert not t3.is_alive()
    with sf() as s:
        job = s.get(GenerationJob, "j-f1c")
        assert job.status == "cancelled"
        assert job.cancel_requested is True
        assert "event-unset ordinary failure" in job.error


def test_fr02_integrity_unknown_and_cleanup_precedence(settings):
    """FR-02: integrity-marked and unmarked (unknown-materiality)
    exceptions keep an explicit 'failed' disposition even with a
    persisted acceptance; unrecoverable work-dir residue on the
    cancellation path is a material cleanup failure; non-opt-in jobs
    ignore the markers entirely (legacy precedence preserved)."""
    for jid, factory, needle in (
        ("j-f2a", lambda: _integrity("stub integrity failure"),
         "integrity failure keeps explicit 'failed'"),
        ("j-f2b", lambda: RuntimeError("unmarked mystery"),
         "unknown-materiality failure keeps explicit 'failed'"),
    ):
        started, gate = threading.Event(), threading.Event()
        stub = _GateStubAdapter(started, gate, exc_factory=factory)
        je, sf = _engine(settings, stub)
        _mk_job(sf, jid=jid)
        t = threading.Thread(
            target=lambda je=je, jid=jid: asyncio.run(je._execute(jid)),
            daemon=True)
        t.start()
        assert started.wait(30)
        assert je.request_cancel(jid) == "cancelling"
        gate.set()
        t.join(30)
        assert not t.is_alive()
        with sf() as s:
            job = s.get(GenerationJob, jid)
            assert job.status == "failed"
            assert job.cancel_requested is True
            assert needle in job.error

    # material cleanup failure: an un-unlinkable work-dir residue on the
    # cancellation path lands 'failed' with a durable diagnostic (CL2) —
    # Windows refuses unlink on an open file, deterministically.
    started, gate = threading.Event(), threading.Event()
    held = []

    def _residue(h):
        held.append(open(Path(h.work_dir)  # noqa: SIM115 — the open
                         / f"{h.job_id}-residue.tmp", "wb"))  # handle is
        # deliberately retained to block unlink deterministically.

    stub = _GateStubAdapter(
        started, gate,
        exc_factory=lambda: JobCancelled(),
        on_unblock=_residue)
    je, sf = _engine(settings, stub)
    _mk_job(sf, jid="j-f2c")
    work = Path(settings.data_dir) / "jobs" / "p1"
    work.mkdir(parents=True, exist_ok=True)
    t = threading.Thread(target=lambda: asyncio.run(je._execute("j-f2c")),
                         daemon=True)
    t.start()
    assert started.wait(30)
    assert je.request_cancel("j-f2c") == "cancelling"
    gate.set()
    t.join(30)
    assert not t.is_alive()
    assert held, "residue file was not created by the stub"
    with sf() as s:
        job = s.get(GenerationJob, "j-f2c")
        assert job.status == "failed"
        assert "material cleanup failure" in job.error
        assert job.cancel_requested is True
    held[0].close()
    (work / "j-f2c-residue.tmp").unlink(missing_ok=True)

    # non-opt-in: the ordinary marker is advisory only — the legacy
    # unconditional failure write is preserved
    started, gate = threading.Event(), threading.Event()
    stub = _GateStubAdapter(
        started, gate, adapter_id="ops.r544plain", opt_in=False,
        exc_factory=lambda: _ordinary("non-opt-in ordinary"))
    je, sf = _engine(settings, stub)
    _mk_job(sf, jid="j-f2d", adapter_id="ops.r544plain")
    t = threading.Thread(target=lambda: asyncio.run(je._execute("j-f2d")),
                         daemon=True)
    t.start()
    assert started.wait(30)
    assert je.request_cancel("j-f2d") == "cancelling"
    gate.set()
    t.join(30)
    assert not t.is_alive()
    with sf() as s:
        job = s.get(GenerationJob, "j-f2d")
        assert job.status == "failed"  # legacy precedence kept
        assert job.cancel_requested is True
        assert "non-opt-in ordinary" in job.error


# ==================== R4C — request-side acceptance ordering ============
# N2E recurrence (F-CI07): request_cancel published the live cancel event
# BEFORE its conditional acceptance transition — a worker that reacts
# instantly can commit terminal 'cancelled' inside the request window, so
# the request's UPDATEs no-op and it is misreported 'terminal' (HTTP 409)
# although the request itself caused the cancellation. The barrier below
# is a real before_cursor_execute seam on the engine's own database — it
# holds the acceptance UPDATE until the worker's terminal commit lands,
# recreating the vulnerable ordering deterministically. No sleeps, no
# monkeypatching of the state-transition mechanism.

from sqlalchemy import event as _sa_event


class _EventReactiveStub(_GateStubAdapter):
    """Wakes the instant the job's real cancel event is published, then
    raises JobCancelled through a test-owned gate — a worker that reaches
    terminal 'cancelled' inside the request's acceptance window."""

    def __init__(self, started, observed, release):
        super().__init__(started, release)
        self._observed = observed

    async def run(self, handle):
        yield {"progress": 0.5}
        self._started.set()
        await asyncio.to_thread(handle.cancel_event.wait)
        self._observed.set()
        await asyncio.to_thread(self._gate.wait)
        handle.check_cancel()
        yield {"done": True, "output": {}}


def test_r4c01_accepted_cancel_survives_instant_worker_terminal(settings):
    """R4C-01/R4C-02: a worker reacting instantly to the cancel event and
    committing 'cancelled' before the request's acceptance UPDATE must
    not turn that request into 'terminal' — acceptance commits first, the
    event is published only after, and the request returns 'cancelling'
    with cancel_requested persisted."""
    started, observed = threading.Event(), threading.Event()
    worker_release, cas_release, cas_hit = (
        threading.Event() for _ in range(3))
    stub = _EventReactiveStub(started, observed, worker_release)
    run_migrations(settings.db_url)
    eng = create_engine_for(settings.db_url)
    reg = AdapterRegistry()
    reg.register(stub)
    je = JobEngine(session_factory(eng), reg, EventBus(), settings.data_dir)
    sf = session_factory(create_engine_for(settings.db_url))
    _mk_job(sf, jid="j-r4c")

    @_sa_event.listens_for(eng, "before_cursor_execute")
    def _hold_acceptance(conn, cursor, statement, parameters, ctx, many):
        if statement.lstrip().upper().startswith("UPDATE") \
                and "cancel_requested" in statement:
            cas_hit.set()
            cas_release.wait(30)

    res: list[str] = []
    t_w = threading.Thread(
        target=lambda: asyncio.run(je._execute("j-r4c")), daemon=True)
    t_w.start()
    assert started.wait(30)
    t_rc = threading.Thread(
        target=lambda: res.append(je.request_cancel("j-r4c")), daemon=True)
    t_rc.start()
    assert cas_hit.wait(30)
    if observed.wait(5):
        # Vulnerable ordering — the event was published before acceptance
        # committed: let the worker's terminal commit land inside the
        # request's CAS window before releasing the held UPDATE.
        worker_release.set()
        t_w.join(30)
    cas_release.set()
    t_rc.join(30)
    worker_release.set()
    t_w.join(30)
    assert res == ["cancelling"]
    with sf() as s:
        job = s.get(GenerationJob, "j-r4c")
        assert job.cancel_requested is True
        assert job.status == "cancelled"
    # R4C-06: a repeated request on the terminal row stays 'terminal'.
    assert je.request_cancel("j-r4c") == "terminal"


# ==================== BR1 — competing requests + event lifetime ========
# F-CI15 / N2ER-29..32: two independently executing request_cancel calls
# race on the same running job through a real two-thread barrier held
# inside the acceptance UPDATE itself — genuine concurrency, no sleeps,
# no probabilistic repetition. The established repeated-request contract
# (ER-03: a second request on a still-'running' row is idempotent
# 'cancelling') governs the competing loser: the running CAS writes the
# same cancel_requested=True value, so BOTH requests legitimately
# commit acceptance and return 'cancelling'.


def test_br1c01_concurrent_competing_cancel_requests(settings):
    """BR1/F-CI15: barrier-synchronized competing request_cancel calls on
    one running job — both inside the CAS window simultaneously; both
    commit the same idempotent acceptance and return 'cancelling'; the
    flag is persisted once; the event publishes only after committed
    acceptance; the job ends 'cancelled' with registration removed."""
    started, gate = threading.Event(), threading.Event()
    stub = _GateStubAdapter(started, gate)
    run_migrations(settings.db_url)
    eng = create_engine_for(settings.db_url)
    reg = AdapterRegistry()
    reg.register(stub)
    je = JobEngine(session_factory(eng), reg, EventBus(), settings.data_dir)
    sf = session_factory(create_engine_for(settings.db_url))
    _mk_job(sf, jid="j-cc")

    # Synchronize ENTRY into the CAS phase: each request thread's first
    # acceptance UPDATE waits for its sibling, then both race the real
    # single-writer lock — the loser busy-retries (WAL busy_timeout) and
    # commits its idempotent acceptance after the winner's commit. A
    # mid-transaction barrier would be an illegitimate interleaving —
    # SQLite admits only one open write transaction.
    bar = threading.Barrier(2)
    entered: set = set()

    @_sa_event.listens_for(eng, "before_cursor_execute")
    def _pair(conn, cursor, statement, parameters, ctx, many):
        if threading.current_thread().name in ("cc-a", "cc-b") \
                and statement.lstrip().upper().startswith("UPDATE") \
                and "cancel_requested" in statement:
            ident = threading.get_ident()
            if ident not in entered:
                entered.add(ident)
                bar.wait(30)

    t_w = threading.Thread(
        target=lambda: asyncio.run(je._execute("j-cc")), daemon=True)
    t_w.start()
    assert started.wait(30)
    res: list[str] = []
    ta = threading.Thread(target=lambda: res.append(
        je.request_cancel("j-cc")), name="cc-a", daemon=True)
    tb = threading.Thread(target=lambda: res.append(
        je.request_cancel("j-cc")), name="cc-b", daemon=True)
    ta.start(); tb.start()
    ta.join(30); tb.join(30)
    gate.set()
    t_w.join(30)
    assert not ta.is_alive() and not tb.is_alive()
    assert not t_w.is_alive()
    # Competing-loser contract: identical idempotent acceptance — no
    # request is rejected 'terminal' while a sibling's flag persists.
    assert sorted(res) == ["cancelling", "cancelling"]
    with sf() as s:
        job = s.get(GenerationJob, "j-cc")
        assert job.cancel_requested is True
        assert job.status == "cancelled"
    assert stub.saw_event is True
    assert "j-cc" not in je._cancel_events


def test_br1c02_acceptance_rollback_and_event_lifetime(settings):
    """BR1/N2ER-29..32: (a) a forced acceptance-transition failure rolls
    back cleanly — flag unpersisted, event never signalled; (b) a
    request held inside its commit while the worker finishes and
    unregisters finds NO event to signal on release — post-commit/
    pre-event completion cannot resurrect a stale reference; (c) an
    unsuccessful request on the terminal row signals nothing."""
    started, gate, armed, release = (threading.Event() for _ in range(4))
    captured: list = []
    stub = _GateStubAdapter(
        started, gate, adapter_id="ops.br1stub",
        on_unblock=lambda h: captured.append(h.cancel_event))
    run_migrations(settings.db_url)
    eng = create_engine_for(settings.db_url)
    reg = AdapterRegistry()
    reg.register(stub)
    je = JobEngine(session_factory(eng), reg, EventBus(), settings.data_dir)
    sf = session_factory(create_engine_for(settings.db_url))

    # (a) acceptance-transition failure -> rollback, no event signal
    _mk_job(sf, jid="j-rb", status="running")
    fake = threading.Event()
    je._cancel_events["j-rb"] = fake  # registration boundary present

    @_sa_event.listens_for(eng, "before_cursor_execute")
    def _boom(conn, cursor, statement, parameters, ctx, many):
        if statement.lstrip().upper().startswith("UPDATE") \
                and "cancel_requested" in statement:
            raise RuntimeError("forced acceptance failure")

    with pytest.raises(Exception) as ei:
        je.request_cancel("j-rb")
    assert "forced acceptance failure" in str(ei.value)
    _sa_event.remove(eng, "before_cursor_execute", _boom)
    with sf() as s:
        job = s.get(GenerationJob, "j-rb")
        assert job.status == "running"          # rolled back
        assert job.cancel_requested is False
    assert not fake.is_set()                    # no signal on failure

    # (b) post-commit / pre-event completion: the request holds inside
    # its commit; the worker commits 'cancelled' and the registration is
    # popped in the gap — the released request finds nothing to signal.
    _mk_job(sf, jid="j-pl", adapter_id="ops.br1stub")
    t_w = threading.Thread(
        target=lambda: asyncio.run(je._execute("j-pl")),
        name="worker", daemon=True)
    t_w.start()
    assert started.wait(30)
    assert je._cancel_events.get("j-pl") is not None  # registered

    parked = threading.Event()

    @_sa_event.listens_for(je._sf, "after_commit")
    def _gate_commit(sess):
        if armed.is_set() and threading.current_thread().name == "req":
            parked.set()
            release.wait(30)

    res: list[str] = []
    t_rc = threading.Thread(target=lambda: res.append(
        je.request_cancel("j-pl")), name="req", daemon=True)
    armed.set()
    t_rc.start()
    assert parked.wait(30)          # request is inside its commit
    gate.set()                      # now let the worker finish first
    t_w.join(30)
    assert not t_w.is_alive()
    assert je._cancel_events.get("j-pl") is None  # popped after commit
    release.set()
    t_rc.join(30)
    assert not t_rc.is_alive()
    _sa_event.remove(je._sf, "after_commit", _gate_commit)
    assert res == ["cancelling"]
    with sf() as s:
        job = s.get(GenerationJob, "j-pl")
        assert job.status == "cancelled"
        assert job.cancel_requested is True
    assert captured and not captured[0].is_set()  # stale event unsignalled

    # (c) unsuccessful competing request on the terminal row signals
    # nothing — a popped/stale reference can never be resurrected.
    probe = threading.Event()
    je._cancel_events["j-pl"] = probe
    assert je.request_cancel("j-pl") == "terminal"
    assert not probe.is_set()
    je._cancel_events.pop("j-pl", None)
