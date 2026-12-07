"""REHP-1B ECG regression: spec validation, namespace init, budget
ledger locking/reservation, launch ownership and synthetic direct-child
execution. Tier-2 governance infrastructure tests — isolated synthetic
fixtures only, no application-domain imports, no production consumers.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time

import pytest

from governance import budget_ledger, ecg_runner, ecg_spec


def _root(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir(exist_ok=True)
    return str(root)


def _cwd(tmp_path):
    d = tmp_path / "cwd"
    d.mkdir(exist_ok=True)
    return str(d)


def _spec(tmp_path, argv, exec_id="exec-1", **over):
    s = {
        "schema": "ecg-spec/v1",
        "authorization_id": "auth-test",
        "evidence_root": _root(tmp_path),
        "executable": sys.executable,
        "argv": argv,
        "cwd": _cwd(tmp_path),
        "exec_id": exec_id,
        "env": {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows")},
        "budget": 5,
        "timeout_seconds": 30,
    }
    s.update(over)
    return s


def _init(tmp_path, spec, budget=None):
    v = ecg_spec.validate_authorization(spec)
    budget_ledger.init_namespace(
        _root(tmp_path),
        spec["authorization_id"],
        v["digest"],
        budget=budget if budget is not None else spec["budget"],
    )
    return v


def _ns_dir(tmp_path, spec):
    v = ecg_spec.validate_authorization(spec)
    return budget_ledger.namespace_dir(
        _root(tmp_path), spec["authorization_id"], v["digest"]
    )


class TestEcgSpecValidation:
    def test_valid_spec_accepted(self, tmp_path):
        v = ecg_spec.validate_authorization(_spec(tmp_path, ["-c", "pass"]))
        assert v["digest"]
        assert len(v["digest"]) == 64

    def test_unknown_schema_version_rejected(self, tmp_path):
        s = _spec(tmp_path, ["-c", "pass"], schema="ecg-spec/v9")
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_unknown_field_rejected(self, tmp_path):
        s = _spec(tmp_path, ["-c", "pass"], bogus_field=1)
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_wrong_type_rejected(self, tmp_path):
        s = _spec(tmp_path, ["-c", "pass"])
        s["argv"] = "not-a-list"
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_oversize_spec_rejected(self, tmp_path):
        s = _spec(tmp_path, ["-c", "pass"])
        s["metadata"] = {"pad": "x" * (ecg_spec.CEILINGS["spec_size_bytes"])}
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_nonfinite_rejected(self, tmp_path):
        s = _spec(tmp_path, ["-c", "pass"], metadata={"x": float("nan")})
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_argv_aggregate_bound(self, tmp_path):
        big = "a" * 8000  # each arg within the 8192 ceiling
        s = _spec(tmp_path, ["-c"] + [big] * 6)
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_relative_executable_rejected(self, tmp_path):
        s = _spec(tmp_path, ["-c", "pass"], executable="python.exe")
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_digest_deterministic_and_self_excluding(self, tmp_path):
        s = _spec(tmp_path, ["-c", "pass"])
        d1 = ecg_spec.content_digest(s)
        s2 = dict(s, authorization_digest=d1)
        assert ecg_spec.content_digest(s2) == d1
        s3 = dict(s, exec_id="exec-2")
        assert ecg_spec.content_digest(s3) == d1

    def test_authorization_digest_mismatch_rejected(self, tmp_path):
        s = _spec(tmp_path, ["-c", "pass"])
        s["authorization_digest"] = "0" * 64
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)


class TestNamespaceInit:
    def test_init_creates_descriptor(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        ns = _ns_dir(tmp_path, spec)
        desc = json.loads(
            open(os.path.join(ns, "namespace.json"), encoding="utf-8").read()
        )
        assert desc["authorization_id"] == "auth-test"
        assert desc["budget"] == 5

    def test_repeated_init_conflict_no_reset(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        v = _init(tmp_path, spec)
        with pytest.raises(budget_ledger.InitializationConflict):
            budget_ledger.init_namespace(
                _root(tmp_path), "auth-test", v["digest"], budget=99
            )
        ns = _ns_dir(tmp_path, spec)
        desc = json.loads(
            open(os.path.join(ns, "namespace.json"), encoding="utf-8").read()
        )
        assert desc["budget"] == 5

    def test_missing_namespace_exec_refused(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        result = ecg_runner.execute(spec)
        assert result["dispositions"]["authorization"] == "REFUSED"
        assert "namespace not initialized" in " ".join(result["errors"])

    def test_corrupted_descriptor_refused(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        ns = _ns_dir(tmp_path, spec)
        with open(os.path.join(ns, "namespace.json"), "wb") as f:
            f.write(b"{corrupt")
        with pytest.raises(budget_ledger.CorruptState):
            budget_ledger.reserve(ecg_spec.validate_authorization(spec))

    def test_substituted_root_refused(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        ns = _ns_dir(tmp_path, spec)
        dpath = os.path.join(ns, "namespace.json")
        desc = json.loads(open(dpath, encoding="utf-8").read())
        desc["evidence_root"] = str(tmp_path / "elsewhere")
        with open(dpath, "w", encoding="utf-8") as f:
            json.dump(desc, f)
        with pytest.raises(budget_ledger.NamespaceError):
            budget_ledger.reserve(ecg_spec.validate_authorization(spec))


class TestBudgetLedger:
    def test_reserve_commits_and_verifies(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        own = budget_ledger.reserve(ecg_spec.validate_authorization(spec))
        ns = _ns_dir(tmp_path, spec)
        rp = os.path.join(ns, "reservations", "exec-1.json")
        rec = json.loads(open(rp, encoding="utf-8").read())
        assert rec["status"] == "committed"
        assert rec["exec_id"] == "exec-1"
        assert own.exec_id == "exec-1"

    def test_budget_exhausted_refused(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec, budget=1)
        budget_ledger.reserve(ecg_spec.validate_authorization(spec))
        s2 = _spec(tmp_path, ["-c", "pass"], exec_id="exec-2")
        with pytest.raises(budget_ledger.BudgetExhausted):
            budget_ledger.reserve(ecg_spec.validate_authorization(s2))

    def test_duplicate_exec_id_refused(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        budget_ledger.reserve(ecg_spec.validate_authorization(spec))
        with pytest.raises(budget_ledger.DuplicateExecution):
            budget_ledger.reserve(ecg_spec.validate_authorization(spec))

    def test_corrupted_reservation_refused(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        ns = _ns_dir(tmp_path, spec)
        with open(os.path.join(ns, "reservations", "exec-x.json"), "w") as f:
            json.dump({"schema": "other/v9", "status": "committed"}, f)
        with pytest.raises(budget_ledger.CorruptState):
            budget_ledger.reserve(ecg_spec.validate_authorization(spec))

    def test_actual_cross_process_lock_contention(self, tmp_path):
        ns = tmp_path / "nslock"
        ns.mkdir()
        lock_path = ns / "lock"
        lock_path.write_bytes(b"\0")
        holder = (
            "import msvcrt,os,time,sys\n"
            "fd=os.open(sys.argv[1],os.O_RDWR)\n"
            "msvcrt.locking(fd,msvcrt.LK_NBLCK,1)\n"
            "time.sleep(3)\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", holder, str(lock_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 10
            while not os.path.getsize(lock_path):
                if time.monotonic() > deadline:
                    pytest.fail("holder setup timeout")
                time.sleep(0.05)
            time.sleep(0.5)  # let child acquire
            lk = budget_ledger.NamespaceLock(str(ns), timeout_seconds=0.5)
            with pytest.raises(budget_ledger.LockTimeout):
                lk.acquire()
            proc.wait(timeout=15)
            lk2 = budget_ledger.NamespaceLock(str(ns), timeout_seconds=5)
            lk2.acquire()
            lk2.release()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def test_lock_file_substitution_refused(self, tmp_path):
        ns = tmp_path / "nslock2"
        ns.mkdir()
        target = tmp_path / "elsewhere"
        target.mkdir()
        lock_path = ns / "lock"
        r = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(lock_path), str(target)],
            capture_output=True,
        )
        if r.returncode != 0:
            pytest.fail("junction creation unavailable in this environment")
        lk = budget_ledger.NamespaceLock(str(ns), timeout_seconds=1)
        with pytest.raises(budget_ledger.LockRefused):
            lk.acquire()

    def test_capacity_exhaustion_refused(self, tmp_path):
        spec = _spec(
            tmp_path, ["-c", "pass"], limits={"total_evidence_bytes": 128}
        )
        _init(tmp_path, spec)
        with pytest.raises(budget_ledger.CapacityExhausted):
            budget_ledger.reserve(ecg_spec.validate_authorization(spec))


class TestLaunchOwnership:
    def test_stored_reservation_not_reusable(self, tmp_path):
        own = budget_ledger.LaunchOwnership(ns_dir="x", exec_id="e1")
        own.consume(own.operation_nonce)
        with pytest.raises(budget_ledger.ReplayRefused):
            own.consume(own.operation_nonce)

    def test_second_operation_same_exec_refused(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        budget_ledger.reserve(ecg_spec.validate_authorization(spec))
        with pytest.raises(budget_ledger.DuplicateExecution):
            budget_ledger.reserve(ecg_spec.validate_authorization(spec))


class TestEcgRunner:
    def test_happy_path_exit0_artifacts_terminal_receipt(self, tmp_path):
        spec = _spec(
            tmp_path, ["-c", "import sys;sys.stdout.write('hi');sys.exit(0)"]
        )
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        d = r["dispositions"]
        assert d["execution"] == "OBSERVED_EXIT"
        assert d["exit_status"] == "OBSERVED"
        assert r["exit_code"] == 0
        assert d["output_custody"] == "COMPLETE"
        assert d["publication"] == "COMMITTED"
        assert d["acceptance"] == "NOT_EVALUATED"
        term = json.loads(
            open(r["artifacts"]["terminal"]["path"], encoding="utf-8").read()
        )
        assert term["exec_id"] == "exec-1"
        assert len(term["artifacts"]["outputs"]) == 2
        assert all(o["sha256"] and o["size"] >= 0 for o in term["artifacts"]["outputs"])
        assert r["artifacts"]["receipt"] is not None
        out = [o for o in term["artifacts"]["outputs"] if o["path"].endswith("stdout")]
        assert open(out[0]["path"], "rb").read() == b"hi"

    def test_child_nonzero_exit_observed(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "import sys;sys.exit(7)"])
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["exit_code"] == 7
        assert r["dispositions"]["execution"] == "OBSERVED_EXIT"
        assert r["dispositions"]["exit_status"] == "OBSERVED"

    def test_timeout_terminate_kill_escalation(self, tmp_path):
        spec = _spec(
            tmp_path, ["-c", "import time;time.sleep(60)"], timeout_seconds=1
        )
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["dispositions"]["execution"] == "TIMEOUT"
        assert r["dispositions"]["cleanup"] in ("CLEAN", "UNCERTAIN_ORPHAN_RISK")

    def test_inherited_handle_bounded_wait(self, tmp_path):
        spec = _spec(
            tmp_path,
            [
                "-c",
                "import subprocess,sys,time;"
                "subprocess.Popen([sys.executable,'-c','import time;time.sleep(8)'],"
                "stdout=sys.stdout,stderr=sys.stderr);"
                "time.sleep(0.3)",
            ],
            timeout_seconds=10,
            limits={"cleanup_seconds": 1},
        )
        _init(tmp_path, spec)
        start = time.monotonic()
        r = ecg_runner.execute(spec)
        elapsed = time.monotonic() - start
        assert elapsed < 30
        assert r["dispositions"]["execution"] == "OBSERVED_EXIT"
        assert r["dispositions"]["cleanup"] == "UNCERTAIN_ORPHAN_RISK"

    def test_output_truncation_partial_custody(self, tmp_path):
        spec = _spec(
            tmp_path,
            ["-c", "import sys;sys.stdout.write('x'*500)"],
            limits={"stdout_bytes": 100, "stderr_bytes": 100},
        )
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["dispositions"]["output_custody"] == "PARTIAL"
        outs = r["artifacts"]["outputs"]
        so = [o for o in outs if o["path"].endswith("stdout")][0]
        assert so["truncated"] is True
        assert so["size"] == 100

    def test_failed_to_launch_terminal_published(self, tmp_path):
        fake = tmp_path / "not-an-exe.txt"
        fake.write_text("x")
        spec = _spec(tmp_path, ["arg"], executable=str(fake))
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["dispositions"]["execution"] == "FAILED_TO_LAUNCH"
        assert r["artifacts"]["terminal"] is not None
        ns = _ns_dir(tmp_path, spec)
        assert os.path.lexists(os.path.join(ns, "reservations", "exec-1.json"))

    def test_sensitive_args_digested_not_echoed(self, tmp_path):
        spec = _spec(
            tmp_path,
            ["-c", "pass", "SEKRIT-VALUE"],
            sensitivity={"sensitive_args": True},
        )
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        term = json.loads(
            open(r["artifacts"]["terminal"]["path"], encoding="utf-8").read()
        )
        assert term["argv"] == "<redacted>"
        assert term["argv_digest"]
        assert "SEKRIT-VALUE" not in open(
            r["artifacts"]["terminal"]["path"], encoding="utf-8"
        ).read()

    def test_inspect_never_launches(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "import sys;sys.exit(3)"])
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        ns = _ns_dir(tmp_path, spec)
        obs = budget_ledger.inspect_execution(ns, "exec-1")
        assert obs["state"] == "terminal_present"
        assert obs["reservation"]["exec_id"] == "exec-1"
        obs2 = budget_ledger.inspect_execution(ns, "exec-absent")
        assert obs2["state"] == "absent"

    def test_source_observation_wrong_parent_refused(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        env = dict(os.environ)
        env.update(
            {
                "GIT_AUTHOR_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@t",
            }
        )
        subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True, env=env)
        (repo / "f1").write_text("a")
        subprocess.run(["git", "-C", str(repo), "add", "f1"], check=True, capture_output=True, env=env)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "c1"], check=True, capture_output=True, env=env)
        (repo / "f2").write_text("b")
        subprocess.run(["git", "-C", str(repo), "add", "f2"], check=True, capture_output=True, env=env)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "c2"], check=True, capture_output=True, env=env)
        head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, env=env
        ).stdout.strip()
        parent = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD^"], capture_output=True, text=True, env=env
        ).stdout.strip()
        spec = _spec(
            tmp_path,
            ["-c", "pass"],
            candidate={"repo": str(repo), "commit": head, "parent": head},
        )
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["dispositions"]["authorization"] == "REFUSED"
        assert "parent mismatch" in " ".join(r["errors"])


# ---------------------------------------------------------------------------
# REHP-1B-H12 v2 additions: lineage-scoped launch fence, persistent stop,
# unresolved obligations, recovery/continuation, nested authority, input
# observation point. All existing identities above are preserved verbatim.
# ---------------------------------------------------------------------------

from governance import lineage as _lineage


def _v2spec(tmp_path, argv=None, exec_id="exec-1", root_id="lin-ecg", **over):
    s = {
        "schema": "ecg-spec/v2",
        "authorization_id": "auth-v2",
        "evidence_root": _root(tmp_path),
        "executable": sys.executable,
        "argv": argv if argv is not None else ["-c", "pass"],
        "cwd": _cwd(tmp_path),
        "exec_id": exec_id,
        "env": {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows")},
        "budget": 5,
        "timeout_seconds": 30,
        "lineage": {"root_id": root_id},
    }
    s.update(over)
    return s


def _v2setup(tmp_path, spec, root_id="lin-ecg"):
    root = _root(tmp_path)
    v = ecg_spec.validate_authorization(spec)
    if not os.path.lexists(
        os.path.join(_lineage.root_dir(root, root_id), "root.json")
    ):
        _lineage.init_root(
            root, root_id, spec["authorization_id"], v["digest"]
        )
    ns_dir = budget_ledger.namespace_dir(
        root, spec["authorization_id"], v["digest"]
    )
    ns_id = os.path.basename(ns_dir)
    if not os.path.lexists(
        os.path.join(
            _lineage.root_dir(root, root_id), "children", f"{ns_id}.json"
        )
    ):
        _lineage.register_child(
            root, root_id, ns_id, spec["authorization_id"], v["digest"]
        )
    if not os.path.lexists(os.path.join(ns_dir, "namespace.json")):
        budget_ledger.init_namespace(
            root, spec["authorization_id"], v["digest"], budget=spec["budget"]
        )
    return v


class TestEcgV2Hardening:
    def test_v2_stop_latch_blocks_launch_after_restart(self, tmp_path):
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        r1 = ecg_runner.execute(spec)
        assert r1["exit_code"] == 0
        _lineage.engage_stop(
            _root(tmp_path), "lin-ecg", "stop-1", "lineage", "owner"
        )
        # Simulated restart: new objects, committed records persist.
        spec2 = _v2spec(tmp_path, exec_id="exec-2")
        r2 = ecg_runner.execute(spec2)
        assert r2["dispositions"]["reservation"] == "REFUSED"
        assert "StopEngaged" in " ".join(r2["errors"])

    def test_v2_stop_after_reservation_blocks_fence(self, tmp_path):
        spec = _v2spec(tmp_path)
        v = _v2setup(tmp_path, spec)
        ownership = budget_ledger.reserve(v)
        _lineage.engage_stop(
            _root(tmp_path), "lin-ecg", "stop-1", "lineage", "owner"
        )
        with pytest.raises(budget_ledger.StopEngaged):
            budget_ledger.launch_fence(v, ownership, lambda: {"proc": None})

    def test_v2_concurrent_launch_and_stop_serialized(self, tmp_path):
        spec = _v2spec(tmp_path)
        v = _v2setup(tmp_path, spec)
        ownership = budget_ledger.reserve(v)
        outcomes = {}

        def engage():
            _lineage.engage_stop(
                _root(tmp_path), "lin-ecg", "stop-c", "lineage", "owner"
            )

        t = threading.Thread(target=engage)
        t.start()
        try:
            budget_ledger.launch_fence(v, ownership, lambda: {"proc": None, "pid": None})
            outcomes["fence"] = "launched"
        except budget_ledger.StopEngaged:
            outcomes["fence"] = "refused"
        t.join()
        # Exactly one ordering won; both outcomes are legitimate and the
        # committed stop is durable either way.
        assert outcomes["fence"] in ("launched", "refused")
        stops = _lineage.load_stops(_root(tmp_path), "lin-ecg")
        assert len(stops) == 1

    def test_v2_launch_record_published(self, tmp_path):
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["exit_code"] == 0
        ns = _ns_dir(tmp_path, spec)
        launch = json.loads(
            open(os.path.join(ns, "launches", "exec-1.json"), encoding="utf-8").read()
        )
        assert launch["schema"] == "ecg-launch/v1"
        assert launch["status"] == "created"
        assert isinstance(launch["pid"], int)

    def test_v2_unresolved_blocks_scope_until_reconciled(self, tmp_path):
        spec = _v2spec(tmp_path)
        v = _v2setup(tmp_path, spec)
        budget_ledger.reserve(v)  # committed, never launched
        spec2 = _v2spec(tmp_path, exec_id="exec-2")
        r = ecg_runner.execute(spec2)
        assert r["dispositions"]["reservation"] == "REFUSED"
        assert "UnresolvedBlocked" in " ".join(r["errors"])
        ns = _ns_dir(tmp_path, spec)
        _lineage.reconcile_execution(ns, "exec-1", _root(tmp_path))
        v2 = ecg_spec.validate_authorization(spec2)
        assert budget_ledger.reserve(v2).exec_id == "exec-2"

    def test_v2_recovery_success_keeps_latch(self, tmp_path):
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        assert ecg_runner.execute(spec)["exit_code"] == 0
        _lineage.engage_stop(
            _root(tmp_path), "lin-ecg", "stop-1", "lineage", "owner"
        )
        _lineage.grant_recovery(
            _root(tmp_path), "lin-ecg", "cap-1", covers_scope="lineage",
            permitted_operation="recovery", allowed_exec_ids=["exec-r1"],
        )
        spec_r = _v2spec(
            tmp_path, exec_id="exec-r1",
            recovery={"recovery_capability": "cap-1"},
        )
        _v2setup(tmp_path, spec_r)
        rr = ecg_runner.execute(spec_r)
        assert rr["exit_code"] == 0
        # Latch remains: a normal exec still refuses.
        spec3 = _v2spec(tmp_path, exec_id="exec-3")
        r3 = ecg_runner.execute(spec3)
        assert r3["dispositions"]["reservation"] == "REFUSED"
        assert "StopEngaged" in " ".join(r3["errors"])
        # Recovery capability is single-use: replay refused.
        spec_r2 = _v2spec(
            tmp_path, exec_id="exec-r2",
            recovery={"recovery_capability": "cap-1"},
        )
        r4 = ecg_runner.execute(spec_r2)
        assert r4["dispositions"]["reservation"] == "REFUSED"

    def test_v2_revocation_during_execution_prospective(self, tmp_path):
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        assert ecg_runner.execute(spec)["exit_code"] == 0
        _lineage.revoke(_root(tmp_path), "lin-ecg", "auth-v2")
        spec2 = _v2spec(tmp_path, exec_id="exec-2")
        r = ecg_runner.execute(spec2)
        assert r["dispositions"]["reservation"] == "REFUSED"
        assert "AuthorityRevoked" in " ".join(r["errors"])

    def test_v2_nested_without_allowance_refused(self, tmp_path):
        spec = _v2spec(tmp_path)  # no nested_allowance -> default 0
        _v2setup(tmp_path, spec)
        assert ecg_runner.execute(spec)["exit_code"] == 0
        child = _v2spec(
            tmp_path, exec_id="exec-child",
            authorization_id="auth-v2-child",
            nested={"parent_exec_id": "exec-1", "carved_budget": 1},
        )
        _v2setup(tmp_path, child)
        r = ecg_runner.execute(child)
        assert r["dispositions"]["reservation"] == "REFUSED"

    def test_v2_input_mutation_refused_at_fence(self, tmp_path):
        inp = tmp_path / "prepared-input.txt"
        inp.write_bytes(b"expected-bytes")
        import hashlib

        digest = hashlib.sha256(b"expected-bytes").hexdigest()
        spec = _v2spec(
            tmp_path,
            input_profile={
                "profile_id": "p1",
                "input_path": str(inp),
                "input_sha256": digest,
            },
        )
        _v2setup(tmp_path, spec)
        inp.write_bytes(b"mutated-after-validation")
        r = ecg_runner.execute(spec)
        assert r["dispositions"]["execution"] == "REFUSED"
        ns = _ns_dir(tmp_path, spec)
        launch = json.loads(
            open(
                os.path.join(ns, "launches", "exec-1.json"),
                encoding="utf-8",
            ).read()
        )
        assert launch["status"] == "refused"

    def test_v1_specs_unchanged_no_fence_no_lineage(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["exit_code"] == 0
        ns = _ns_dir(tmp_path, spec)
        assert not os.path.isdir(os.path.join(ns, "launches"))
        assert not os.path.isdir(
            os.path.join(_root(tmp_path), "lineage")
        )


# ---------------------------------------------------------------------------
# REHP-1B-H12-H1 additions: stop/revocation commitment serializes with
# covered process creation through the root coordination domain
# (ECG-R33-amend). Deterministic coverage: commitment cannot complete while
# the domain is held; a timeout/failed publication is not engagement; a
# committed stop does not terminate a running child but latches all
# subsequent ordinary launches. All existing identities preserved verbatim.
# ---------------------------------------------------------------------------


class TestStopRevocationLinearization:
    def test_stop_serializes_under_held_root_lock(self, tmp_path):
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        root = _root(tmp_path)
        v = ecg_spec.validate_authorization(spec)
        ownership = budget_ledger.reserve(v)
        lock_path = _lineage.root_lock_path(root, "lin-ecg")
        external = budget_ledger.NamespaceLock(
            "", timeout_seconds=10, lock_path=lock_path
        )
        external.acquire()
        result = {}
        ready = threading.Event()

        def engage():
            ready.set()
            try:
                _lineage.engage_stop(
                    root, "lin-ecg", "stop-h1", "lineage", "owner"
                )
                result["engaged"] = True
            except Exception as e:  # noqa: BLE001 - observation only
                result["error"] = e

        t = threading.Thread(target=engage)
        t.start()
        ready.wait(5)
        # While the coordination domain is held by another principal the
        # commitment must not complete. Bounded observation window.
        t.join(timeout=0.5)
        assert t.is_alive()
        assert result == {}
        external.release()
        t.join(timeout=10)
        assert result.get("engaged") is True
        stops = _lineage.load_stops(root, "lin-ecg")
        assert len(stops) == 1
        with pytest.raises(budget_ledger.StopEngaged):
            budget_ledger.launch_fence(
                v, ownership, lambda: {"proc": None, "pid": None}
            )

    def test_revocation_serializes_under_held_root_lock(self, tmp_path):
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        root = _root(tmp_path)
        v = ecg_spec.validate_authorization(spec)
        ownership = budget_ledger.reserve(v)
        lock_path = _lineage.root_lock_path(root, "lin-ecg")
        external = budget_ledger.NamespaceLock(
            "", timeout_seconds=10, lock_path=lock_path
        )
        external.acquire()
        result = {}

        def do_revoke():
            try:
                _lineage.revoke(root, "lin-ecg", "auth-v2")
                result["done"] = True
            except Exception as e:  # noqa: BLE001 - observation only
                result["error"] = e

        t = threading.Thread(target=do_revoke)
        t.start()
        t.join(timeout=0.5)
        assert t.is_alive()
        assert result == {}
        external.release()
        t.join(timeout=10)
        assert result.get("done") is True
        assert len(_lineage.load_revocations(root, "lin-ecg")) == 1
        with pytest.raises(budget_ledger.AuthorityRevoked):
            budget_ledger.launch_fence(
                v, ownership, lambda: {"proc": None, "pid": None}
            )

    def test_stop_while_child_alive_no_termination_latch_persists(
        self, tmp_path
    ):
        marker = str(tmp_path / "ready.marker")
        release = str(tmp_path / "release.marker")
        code = (
            "import os,time\n"
            f"open({marker!r},'w').write('ready')\n"
            "d=time.monotonic()+25\n"
            f"while not os.path.exists({release!r}) and time.monotonic()<d:"
            " time.sleep(0.02)\n"
        )
        spec = _v2spec(tmp_path, argv=["-c", code])
        _v2setup(tmp_path, spec)
        out = {}

        def run():
            out["r"] = ecg_runner.execute(spec)

        t = threading.Thread(target=run)
        t.start()
        deadline = time.monotonic() + 10
        while not os.path.exists(marker) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert os.path.exists(marker)
        _lineage.engage_stop(
            _root(tmp_path), "lin-ecg", "stop-alive", "lineage", "owner"
        )
        # Existing running process is not automatically terminated.
        assert t.is_alive()
        open(release, "w").write("go")
        t.join(timeout=10)
        r = out["r"]
        assert r["exit_code"] == 0
        # Latch persists: subsequent ordinary launch refuses. Same argv ->
        # same authorization digest -> same namespace (exec_id is excluded).
        spec2 = _v2spec(tmp_path, argv=["-c", code], exec_id="exec-2")
        r2 = ecg_runner.execute(spec2)
        assert r2["dispositions"]["reservation"] == "REFUSED"
        assert "StopEngaged" in " ".join(r2["errors"])

    def test_stop_publication_timeout_not_engaged(self, tmp_path):
        spec = _v2spec(tmp_path)
        _v2setup(tmp_path, spec)
        root = _root(tmp_path)
        lock_path = _lineage.root_lock_path(root, "lin-ecg")
        external = budget_ledger.NamespaceLock(
            "", timeout_seconds=10, lock_path=lock_path
        )
        external.acquire()
        try:
            with pytest.raises(_lineage.LockTimeout):
                _lineage.engage_stop(
                    root,
                    "lin-ecg",
                    "stop-to",
                    "lineage",
                    "owner",
                    lock_timeout=0.3,
                )
            # A timed-out/failed publication is not engagement.
            assert _lineage.load_stops(root, "lin-ecg") == []
        finally:
            external.release()
        _lineage.engage_stop(
            root, "lin-ecg", "stop-to", "lineage", "owner"
        )
        assert len(_lineage.load_stops(root, "lin-ecg")) == 1


class TestEcgV2CustodyIntegration:
    def test_v2_execution_publishes_full_custody_set(self, tmp_path):
        spec = _v2spec(
            tmp_path,
            ["-c", "import sys;sys.stdout.write('hi');sys.exit(0)"],
        )
        _v2setup(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["exit_code"] == 0
        ns = _ns_dir(tmp_path, spec)
        for sub in ("occurrences", "exit_observations", "captures",
                    "terminal", "receipts"):
            assert os.path.lexists(
                os.path.join(ns, sub, "exec-1.json")
            ), sub
        t = json.loads(
            open(
                os.path.join(ns, "terminal", "exec-1.json"),
                encoding="utf-8",
            ).read()
        )
        assert t["schema"] == "ecg-terminal/v2"
        assert t["custody"]["terminal_scope"] == "evidence-preservation"
