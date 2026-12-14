"""REHP-2-H1: maintained concurrent-publication regression.

Genuine competing-process publication against the ACTUAL production
primitive ``governance.dep_lock._publish_atomic``, plus bounded parity
coverage for ``governance.publication.publish_final``.  Spawn-context
child processes, deterministic release-gate synchronization and
measured interval intersection — no arbitrary sleeps as the primary
synchronization mechanism.

Originating evidence: REHP-2 OD96 external concurrency qualification
(30/30 trials, spawn processes, both winner orders).  That was
one-time external evidence; this file is the maintained tracked
regression (acceptance requirements H1-01..12).
"""

import hashlib
import multiprocessing as mp
import os
import time

import pytest

from governance import dep_lock as D
from governance import publication as P

_JOIN_BUDGET_S = 30            # bounded join per child (well under 60s cap)
_QUEUE_BUDGET_S = 10           # bounded queue drain
_TRIALS_PER_MODE = 4           # predetermined, bounded, all retained
_GATE_DELAY_NS = 2_000_000_000  # park both children at the release gate
_PAYLOAD_A = b"PAYLOAD-AAA-REHP2H1"
_PAYLOAD_B = b"PAYLOAD-BBB-REHP2H1-different-length!!"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dep_worker(go_ns, who, payload, part, dst, q,
                wait_event=None, signal_event=None):
    """Spawn child: stage its own caller-owned .part, wait on the release
    gate (and optionally on a completion event signaled by the other
    publisher for deterministic ordered scenarios), publish via the
    production primitive, then report.  The loser performs caller-owned
    cleanup of its staging file itself."""
    with open(part, "xb") as fh:
        fh.write(payload)
    while time.perf_counter_ns() < go_ns:
        pass
    if wait_event is not None:
        wait_event.wait(timeout=_JOIN_BUDGET_S)
    t0 = time.perf_counter_ns()
    err = None
    try:
        D._publish_atomic(part, dst, cleanup_staging=True)
        result = "published"
    except Exception as exc:  # refusal is an expected outcome class
        result = "refused"
        err = f"{type(exc).__name__}: {exc}"
    t1 = time.perf_counter_ns()
    if signal_event is not None:
        signal_event.set()
    survived = os.path.exists(part)
    q.put({"who": who, "t_enter": t0, "t_exit": t1,
           "result": result, "error": err, "part_survives": survived})
    if result == "refused" and survived:
        os.unlink(part)  # caller-owned loser cleanup


def _cleanup_fail_worker(go_ns, payload, part, dst, q):
    """Spawn child publishing with an injected post-publication cleanup
    failure (os.unlink patched in THIS child process only)."""
    with open(part, "xb") as fh:
        fh.write(payload)
    real_unlink = os.unlink

    def _boom(path, *a, **k):
        if os.path.abspath(str(path)) == os.path.abspath(str(part)):
            raise OSError("injected cleanup failure")
        return real_unlink(path, *a, **k)

    os.unlink = _boom
    while time.perf_counter_ns() < go_ns:
        pass
    err = None
    try:
        D._publish_atomic(part, dst, cleanup_staging=True)
        result = "published"
    except Exception as exc:
        result = "incomplete"
        err = f"{type(exc).__name__}: {exc}"
    finally:
        os.unlink = real_unlink
    q.put({"result": result, "error": err,
           "dest_exists": os.path.exists(dst),
           "part_survives": os.path.exists(part)})
    if os.path.exists(part):
        os.unlink(part)


def _pf_worker(go_ns, who, payload, staging_dir, dest, root, q):
    """Spawn child using the secondary primitive: bounded temp creation
    + publish_final, then caller-owned temp cleanup."""
    t0_setup = time.perf_counter_ns()
    tmp = P.create_temp(staging_dir, f"{who}-", payload,
                        max_bytes=len(payload))
    while time.perf_counter_ns() < go_ns:
        pass
    t0 = time.perf_counter_ns()
    err = None
    try:
        P.publish_final(tmp, dest, root)
        result = "published"
    except Exception as exc:
        result = "refused"
        err = f"{type(exc).__name__}: {exc}"
    t1 = time.perf_counter_ns()
    q.put({"who": who, "t_enter": t0, "t_exit": t1,
           "result": result, "error": err})
    if result == "refused" and os.path.exists(tmp):
        os.unlink(tmp)  # caller-owned temp cleanup


def _pair_trial(tmp_path, mode, trial_dir):
    """One two-publisher trial against _publish_atomic.  mode
    "simultaneous" releases both children at the same gate instant
    (genuine contention); mode "controlled-A"/"controlled-B" parks the
    designated loser on a completion Event that the designated winner
    signals after its publish call returns — deterministic publisher
    order at the publication boundary, not a timing preference.
    Returns (records, dst, payloads)."""
    trial_dir.mkdir(parents=True)
    dst = str(trial_dir / "dest.bin")
    payloads = {"A": _PAYLOAD_A, "B": _PAYLOAD_B}
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    go = time.perf_counter_ns() + _GATE_DELAY_NS
    ev = ctx.Event() if mode.startswith("controlled") else None
    wait_a = ev if mode == "controlled-B" else None
    wait_b = ev if mode == "controlled-A" else None
    sig_a = ev if mode == "controlled-A" else None
    sig_b = ev if mode == "controlled-B" else None
    procs = [
        ctx.Process(target=_dep_worker,
                    args=(go, "A", _PAYLOAD_A,
                          str(trial_dir / "A.part"), dst, q),
                    kwargs={"wait_event": wait_a,
                            "signal_event": sig_a}),
        ctx.Process(target=_dep_worker,
                    args=(go, "B", _PAYLOAD_B,
                          str(trial_dir / "B.part"), dst, q),
                    kwargs={"wait_event": wait_b,
                            "signal_event": sig_b}),
    ]
    for p in procs:
        p.start()
    recs = []
    for _ in procs:
        recs.append(q.get(timeout=_QUEUE_BUDGET_S))
    for p in procs:
        p.join(_JOIN_BUDGET_S)
    for p in procs:
        if p.is_alive():
            p.terminate()
            p.join(5)
    q.close()
    return recs, dst, payloads


def _check_trial(recs, dst, payloads, require_overlap):
    """Shared per-trial invariant evaluation; returns verdict dict."""
    winner = [r for r in recs if r["result"] == "published"]
    loser = [r for r in recs if r["result"] == "refused"]
    overlap = max(r["t_enter"] for r in recs) < min(r["t_exit"] for r in recs)
    checks = {
        "exactly_one_winner": len(winner) == 1,
        "exactly_one_loser": len(loser) == 1,
        "loser_explicit_refusal": bool(loser) and loser[0]["error"] is not None,
        "no_silent_child_exception": all(
            (r["result"] == "published") == (r["error"] is None)
            for r in recs),
        "dest_digest_is_winner": os.path.exists(dst) and _sha256(
            open(dst, "rb").read()) == _sha256(
                payloads[winner[0]["who"]]) if winner else False,
        "no_overwrite": os.path.exists(dst) and len(
            open(dst, "rb").read()) == len(
                payloads[winner[0]["who"]]) if winner else False,
        "winner_part_consumed": bool(winner)
            and not winner[0]["part_survives"],
        "loser_part_preserved_for_owner": bool(loser)
            and loser[0]["part_survives"],
    }
    if require_overlap:
        checks["overlap_demonstrated"] = overlap
    return {"records": recs, "overlap_ns": (
        min(r["t_exit"] for r in recs) - max(r["t_enter"] for r in recs)),
        "checks": checks, "pass": all(checks.values())}


def _hardlink_supported(tmp_path) -> bool:
    """Actual bounded capability probe in the intended test filesystem."""
    src = tmp_path / ".cap-probe-src"
    dst = tmp_path / ".cap-probe-dst"
    src.write_bytes(b"probe")
    try:
        os.link(str(src), str(dst))
        return True
    except (NotImplementedError, OSError):
        return False
    finally:
        for p in (src, dst):
            try:
                os.unlink(str(p))
            except OSError:
                pass


class TestConcurrentPublication:
    """H1-01..11: genuine spawn-process contention + safety."""

    def test_h1_hardlink_capability(self, tmp_path):
        """Capability preflight: skip ONLY on genuinely unsupported
        filesystems (policy-consistent conditional skip)."""
        if not _hardlink_supported(tmp_path):
            pytest.skip("env.hardlink-unsupported")

    def test_h1_simultaneous_exactly_one_winner(self, tmp_path):
        """Simultaneous release: overlap demonstrated + full invariants."""
        if not _hardlink_supported(tmp_path):
            pytest.skip("env.hardlink-unsupported")
        for i in range(_TRIALS_PER_MODE):
            recs, dst, payloads = _pair_trial(
                tmp_path, "simultaneous", tmp_path / f"sim-{i}")
            v = _check_trial(recs, dst, payloads, require_overlap=True)
            assert v["pass"], f"trial {i} failed: {v}"

    @pytest.mark.parametrize("first", ["A", "B"])
    def test_h1_controlled_winner_orders(self, tmp_path, first):
        """Controlled ordered competing-publisher scenario: the
        designated loser waits on the designated winner's completion
        Event before attempting, so the publisher order is determined
        by the synchronization protocol, not scheduler behavior.
        A-first: A publishes, B refused.  B-first: B publishes,
        A refused.  (Not a simultaneous-contention claim.)"""
        if not _hardlink_supported(tmp_path):
            pytest.skip("env.hardlink-unsupported")
        mode = f"controlled-{first}"
        for i in range(_TRIALS_PER_MODE):
            recs, dst, payloads = _pair_trial(
                tmp_path, mode, tmp_path / f"{mode}-{i}")
            v = _check_trial(recs, dst, payloads, require_overlap=False)
            assert v["pass"], f"{mode} trial {i} failed: {v}"
            winner = [r for r in recs
                      if r["result"] == "published"][0]["who"]
            assert winner == first, (mode, i, recs)

    def test_h1_cleanup_failure_explicit_incomplete(self, tmp_path):
        """Injected post-publication cleanup failure: explicit incomplete
        operation; destination stays published; residue detectable."""
        if not _hardlink_supported(tmp_path):
            pytest.skip("env.hardlink-unsupported")
        fixdir = tmp_path / "cleanup-fail"
        fixdir.mkdir()
        part, dst = fixdir / "w.part", fixdir / "dest.bin"
        ctx = mp.get_context("spawn")
        q = ctx.Queue()
        p = ctx.Process(
            target=_cleanup_fail_worker,
            args=(time.perf_counter_ns() + _GATE_DELAY_NS, _PAYLOAD_A,
                  str(part), str(dst), q))
        p.start()
        rec = q.get(timeout=_QUEUE_BUDGET_S)
        p.join(_JOIN_BUDGET_S)
        if p.is_alive():
            p.terminate()
            p.join(5)
        q.close()
        assert rec["result"] == "incomplete", rec
        assert "cleanup incomplete" in str(rec["error"])
        # destination was published before the cleanup failure
        assert _sha256(open(dst, "rb").read()) == _sha256(_PAYLOAD_A)

    def test_h1_sequential_collision_control(self, tmp_path):
        """Sequential negative control: second publisher refuses; dest
        bytes remain the first publisher's."""
        fixdir = tmp_path / "seq"
        fixdir.mkdir()
        dst = fixdir / "dest.bin"
        part1, part2 = fixdir / "a.part", fixdir / "b.part"
        part1.write_bytes(_PAYLOAD_A)
        part2.write_bytes(_PAYLOAD_B)
        D._publish_atomic(str(part1), str(dst), cleanup_staging=True)
        with pytest.raises(Exception):
            D._publish_atomic(str(part2), str(dst), cleanup_staging=True)
        assert _sha256(dst.read_bytes()) == _sha256(_PAYLOAD_A)
        part2.unlink()

    def test_h1_publish_final_parity(self, tmp_path):
        """Bounded parity: publish_final under simultaneous contention
        produces exactly one winner + explicit PublicationConflict; plus
        sequential conflict control."""
        if not _hardlink_supported(tmp_path):
            pytest.skip("env.hardlink-unsupported")
        # temps are created inside the allowed root, matching the
        # production caller contract (caller-owned temps live in the
        # destination directory tree).
        root = tmp_path / "pf" / "root"
        staging = root
        root.mkdir(parents=True)
        dst = str(root / "rec.json")
        ctx = mp.get_context("spawn")
        q = ctx.Queue()
        go = time.perf_counter_ns() + _GATE_DELAY_NS
        procs = [
            ctx.Process(target=_pf_worker,
                        args=(go, "A", _PAYLOAD_A, str(staging), dst,
                              str(root), q)),
            ctx.Process(target=_pf_worker,
                        args=(go, "B", _PAYLOAD_B, str(staging), dst,
                              str(root), q)),
        ]
        for p in procs:
            p.start()
        recs = [q.get(timeout=_QUEUE_BUDGET_S) for _ in procs]
        for p in procs:
            p.join(_JOIN_BUDGET_S)
        for p in procs:
            if p.is_alive():
                p.terminate()
                p.join(5)
        q.close()
        winner = [r for r in recs if r["result"] == "published"]
        loser = [r for r in recs if r["result"] == "refused"]
        assert len(winner) == 1 and len(loser) == 1, recs
        assert loser[0]["error"] is not None
        assert _sha256(open(dst, "rb").read()) == _sha256(
            _PAYLOAD_A if winner[0]["who"] == "A" else _PAYLOAD_B)
        overlap = (max(r["t_enter"] for r in recs)
                   < min(r["t_exit"] for r in recs))
        assert overlap, recs
        # sequential conflict control
        t1 = P.create_temp(str(staging), "s1-", b"x", max_bytes=8)
        t2 = P.create_temp(str(staging), "s2-", b"y", max_bytes=8)
        dst2 = str(root / "rec2.json")
        P.publish_final(t1, dst2, str(root))
        with pytest.raises(P.PublicationConflict):
            P.publish_final(t2, dst2, str(root))
        os.unlink(t1)
        os.unlink(t2)
