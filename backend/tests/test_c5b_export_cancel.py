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

from app.adapters.base import JobCancelled, JobHandle
from app.adapters.timeline_export import TimelineExportAdapter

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
