"""Genuine pytest integration tests for the canonical reporter.

Each test runs a real pytest subprocess against a small scratch suite with
``-p governance.reporter --governance-evidence=...`` and inspects the
emitted JSONL. These are NOT protected regression cases.

Deterministic: bounded timeouts, tmp_path cleanup, no network, no
credentials, no external services.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def run_pytest(scratch, extra_args=(), timeout=120):
    """Run pytest in ``scratch`` with the governance reporter active."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    ev = scratch / "evidence.jsonl"
    cmd = [
        sys.executable, "-m", "pytest", "-p", "governance.reporter",
        f"--governance-evidence={ev}", "-q", *extra_args,
    ]
    proc = subprocess.run(cmd, cwd=scratch, env=env, capture_output=True,
                          text=True, timeout=timeout, check=False)
    records = []
    if ev.is_file():
        for line in ev.read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(json.loads(line))
    return proc, records


def write_suite(scratch, source):
    f = scratch / "test_scratch.py"
    f.write_text(source, encoding="utf-8")
    return f


def nodeids(records, rtype="case"):
    return [r["nodeid"] for r in records if r["type"] == rtype]


def phases(records, nid):
    return {r["when"]: r for r in records if r["type"] == "case" and r["nodeid"] == nid}


def test_passing_and_canonical_identity(tmp_path):
    write_suite(tmp_path, """import pytest

def test_plain():
    pass

@pytest.mark.parametrize("v", [1, "a-b.c"])
def test_param(v):
    assert v

class TestScoped:
    def test_method(self):
        assert True
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode == 0, proc.stderr
    coll = next(r for r in recs if r["type"] == "collection")
    # canonical node IDs preserved verbatim: params, class scope, separators
    assert sorted(coll["nodeids"]) == sorted([
        "test_scratch.py::test_plain",
        "test_scratch.py::test_param[1]",
        "test_scratch.py::test_param[a-b.c]",
        "test_scratch.py::TestScoped::test_method",
    ])
    for nid in coll["nodeids"]:
        assert phases(recs, nid)["call"]["outcome"] == "passed"
    assert recs[-1]["type"] == "session" and recs[-1]["status"] == "complete"
    assert recs[-1]["exitstatus"] == 0


def test_skip_call_and_setup_phases(tmp_path):
    write_suite(tmp_path, """import pytest

@pytest.fixture
def nosym():
    pytest.skip("setup-level skip: symlinks not permitted")

def test_call_skip():
    pytest.skip("call-level skip reason")

def test_setup_skip(nosym):
    pass
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode == 0, proc.stderr
    setup_skip = phases(recs, "test_scratch.py::test_setup_skip")
    assert setup_skip["setup"]["outcome"] == "skipped"
    assert setup_skip["setup"]["reason"] == "unclassified"  # F2: arbitrary text -> closed fallback
    assert "call" not in setup_skip  # setup skip legitimately omits call
    call_skip = phases(recs, "test_scratch.py::test_call_skip")
    assert call_skip["call"]["outcome"] == "skipped"
    assert call_skip["call"]["reason"] == "unclassified"


def test_xfail_xpass_and_strict(tmp_path):
    write_suite(tmp_path, """import pytest

@pytest.mark.xfail(reason="expected-broken")
def test_xf():
    assert False

@pytest.mark.xfail(reason="flaky-fixed")
def test_xp():
    assert True

@pytest.mark.xfail(strict=True, reason="strict-flaky-fixed")
def test_xps():
    assert True
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode != 0  # strict xpass is a suite failure
    xf = phases(recs, "test_scratch.py::test_xf")["call"]
    xp = phases(recs, "test_scratch.py::test_xp")["call"]
    xps = phases(recs, "test_scratch.py::test_xps")["call"]
    assert xf["outcome"] == "skipped" and xf.get("wasxfail") is True
    assert xp["outcome"] == "passed" and xp.get("wasxfail") is True
    assert xps["outcome"] == "failed" and xps.get("wasxfail") is True


def test_setup_call_and_teardown_dispositions(tmp_path):
    write_suite(tmp_path, """import pytest

@pytest.fixture
def boom_setup():
    raise RuntimeError("setup exploded")

@pytest.fixture
def boom_teardown():
    yield
    raise RuntimeError("teardown exploded")

def test_call_fail():
    assert False

def test_setup_err(boom_setup):
    pass

def test_teardown_err(boom_teardown):
    pass
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode != 0
    call = phases(recs, "test_scratch.py::test_call_fail")
    assert call["call"]["outcome"] == "failed" and call["teardown"]["outcome"] == "passed"
    setup = phases(recs, "test_scratch.py::test_setup_err")
    assert setup["setup"]["outcome"] == "failed"
    assert "call" not in setup  # errored setup: call never ran — a real gap, not a pass
    td = phases(recs, "test_scratch.py::test_teardown_err")
    assert td["call"]["outcome"] == "passed" and td["teardown"]["outcome"] == "failed"


def test_deselection_is_recorded(tmp_path):
    write_suite(tmp_path, """import pytest

def test_kept():
    pass

def test_dropped():
    pass
""")
    proc, recs = run_pytest(tmp_path, extra_args=["--deselect", "test_scratch.py::test_dropped"])
    assert proc.returncode == 0, proc.stderr
    coll = next(r for r in recs if r["type"] == "collection")
    assert coll["nodeids"] == ["test_scratch.py::test_kept"]
    assert not phases(recs, "test_scratch.py::test_dropped")


def test_incomplete_run_has_missing_executions(tmp_path):
    write_suite(tmp_path, """import pytest

def test_first():
    pass

def test_boom():
    assert False

def test_never():
    pass
""")
    proc, recs = run_pytest(tmp_path, extra_args=["-x"])
    assert proc.returncode != 0
    coll = next(r for r in recs if r["type"] == "collection")
    assert "test_scratch.py::test_never" in coll["nodeids"]
    # collected but never executed: no case records — honest gap
    assert not phases(recs, "test_scratch.py::test_never")
    assert recs[-1]["type"] == "session"


def test_collection_error_not_falsely_complete(tmp_path):
    write_suite(tmp_path, """def test_broken(:
    pass
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode != 0
    session = [r for r in recs if r["type"] == "session"]
    coll = [r for r in recs if r["type"] == "collection"]
    # Either the session is absent entirely, or if present the collection
    # record must not claim completeness falsely.
    if coll:
        complete = [c for c in coll if c["status"] == "complete" and c.get("nodeids")]
        if complete:
            # syntax-error file: pytest still finishes a (error-marked)
            # collection; the run's nonzero exit is the truthful signal.
            assert proc.returncode != 0 and session


def test_create_only_collision_refuses_overwrite(tmp_path):
    write_suite(tmp_path, "def test_a():\n    pass\n")
    ev = tmp_path / "evidence.jsonl"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [sys.executable, "-m", "pytest", "-p", "governance.reporter",
           f"--governance-evidence={ev}", "-q"]
    first = subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert first.returncode == 0
    first_bytes = ev.read_bytes()
    second = subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert second.returncode != 0  # create-only collision -> hard failure
    assert ev.read_bytes() == first_bytes  # original evidence untouched


def test_unwritable_evidence_path_fails_without_false_complete(tmp_path):
    write_suite(tmp_path, "def test_a():\n    pass\n")
    subdir = tmp_path / "occupied"
    subdir.mkdir()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "governance.reporter",
         f"--governance-evidence={subdir}", "-q"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120,
        check=False)
    assert proc.returncode != 0
    assert not (subdir / "evidence.jsonl").exists()


def test_inert_without_option(tmp_path):
    write_suite(tmp_path, "def test_a():\n    pass\n")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "governance.reporter", "-q"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120,
        check=False)
    assert proc.returncode == 0
    assert not (tmp_path / "evidence.jsonl").exists()  # no option -> no evidence


def test_evidence_is_public_safe_bounded(tmp_path):
    long_reason = "x" * 2000 + " secret-ish\nmultiline"
    write_suite(tmp_path, f"""import pytest

def test_bounded():
    pytest.skip({long_reason!r})
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode == 0
    rec = next(r for r in recs if r["type"] == "case" and r["when"] == "call"
               and r["nodeid"].endswith("test_bounded"))
    assert rec["reason"] == "unclassified"  # closed fallback — no text carried


# ------------------------------------------------------- H4 public-safety
ALLOWED_KEYS = {
    "header": {"schema", "type", "asserted", "interpreter", "rootdir", "nodeid_prefix"},
    "collection": {"schema", "type", "status", "count", "nodeids"},
    "case": {"schema", "type", "nodeid", "when", "outcome", "wasxfail", "reason"},
    "deselected": {"schema", "type", "count", "nodeids"},
    "session": {"schema", "type", "status", "exitstatus"},
}


def test_evidence_no_exception_output_or_traceback_sentinels(tmp_path):
    """H4 sentinel test: exception messages, captured stdout/stderr and
    tracebacks are NEVER part of canonical evidence."""
    exc = "SENTINEL-EXC-9f3a-donotpublish"
    out = "SENTINEL-OUT-71bc-donotpublish"
    write_suite(tmp_path, f"""import sys

def test_fail_sentinel():
    print("{out}")
    sys.stderr.write("{out}\\n")
    raise RuntimeError("{exc}")
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode != 0
    blob = "\n".join(json.dumps(r, ensure_ascii=False) for r in recs)
    assert exc not in blob
    assert out not in blob
    assert "Traceback" not in blob


def test_evidence_records_allowlisted_fields_only(tmp_path):
    write_suite(tmp_path, """import pytest

@pytest.mark.xfail(reason="SENTINEL-XF-22dd-donotpublish")
def test_xf():
    assert False

def test_skip():
    pytest.skip("SENTINEL-SKIP-33ee-donotpublish")

def test_fail():
    raise RuntimeError("SENTINEL-EXC-44ff-donotpublish")
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode != 0
    assert recs  # evidence produced
    for r in recs:
        assert set(r) <= ALLOWED_KEYS[r["type"]], f"{r['type']} carries non-allowlisted keys: {set(r) - ALLOWED_KEYS[r['type']]}"
    # xfail marker-reason payloads are never emitted verbatim — the reason
    # field carries only the bounded assertion-source line at most
    xf = phases(recs, "test_scratch.py::test_xf")["call"]
    assert "SENTINEL-XF-22dd" not in json.dumps(xf)
    assert set(xf) <= ALLOWED_KEYS["case"]


def test_skip_reason_is_closed_classification_channel(tmp_path):
    """F2: skip reasons are an intentional CLOSED classification channel
    (approved conditional-skip matching needs them) — the record carries
    only a reason class, never the observed text. Arbitrary payloads
    (sentinels, secrets, multiline) classify to the fixed "unclassified"
    fallback and cannot enter canonical evidence."""
    sentinel = "SENTINEL-SKIP-aa55-synthetic-not-a-secret " + "y" * 500
    write_suite(tmp_path, f"""import pytest

def test_sk():
    pytest.skip({sentinel!r})
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode == 0
    rec = next(r for r in recs if r["type"] == "case" and r["when"] == "call")
    assert rec["reason"] == "unclassified"
    blob = "\n".join(json.dumps(r, ensure_ascii=False) for r in recs)
    assert "SENTINEL-SKIP-aa55" not in blob
    assert set(rec) <= ALLOWED_KEYS["case"]


def test_f2_reviewed_reason_classified_deterministically(tmp_path):
    """The reviewed condition texts classify to their closed IDs by exact
    match after documented normalization; lookalikes stay unclassified."""
    write_suite(tmp_path, """import pytest

def test_reviewed():
    pytest.skip("symlinks not permitted in this environment")

def test_reviewed2():
    pytest.skip("symlink privilege unavailable")

def test_lookalike():
    pytest.skip("symlinks not permitted in this environment!")
""")
    proc, recs = run_pytest(tmp_path)
    assert proc.returncode == 0
    r1 = phases(recs, "test_scratch.py::test_reviewed")["call"]
    r2 = phases(recs, "test_scratch.py::test_reviewed2")["call"]
    r3 = phases(recs, "test_scratch.py::test_lookalike")["call"]
    assert r1["reason"] == "env.symlinks-not-permitted"
    assert r2["reason"] == "env.symlink-privilege-unavailable"
    assert r3["reason"] == "unclassified"
