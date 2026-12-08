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
                 opt_in=True):
        self.profile = CapabilityProfile(
            adapter_id=adapter_id, display_name="R5.4.2 stub",
            adapter_kind="local", tasks=("export",))
        self.cancel_preempts_at_commit = opt_in
        self._started, self._gate = started, gate
        self.saw_event = None

    async def validate(self, request):
        return []

    async def run(self, handle):
        yield {"progress": 0.5, "stage": "stub-run"}
        self._started.set()
        await asyncio.to_thread(self._gate.wait)
        self.saw_event = (handle.cancel_event is not None
                          and handle.cancel_event.is_set())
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
