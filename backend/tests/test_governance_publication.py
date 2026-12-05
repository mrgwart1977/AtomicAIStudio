"""REHP-1B publication-foundation regression: non-replacing publish,
conflict/custody behavior, physical evidence accounting. Tier-2
governance infrastructure tests — isolated synthetic fixtures only.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

import pytest

from governance import budget_ledger, ecg_runner, ecg_spec, publication


def _spec(tmp_path, argv, exec_id="exec-1", **over):
    root = tmp_path / "evidence"
    root.mkdir(exist_ok=True)
    cwd = tmp_path / "cwd"
    cwd.mkdir(exist_ok=True)
    s = {
        "schema": "ecg-spec/v1",
        "authorization_id": "auth-pub",
        "evidence_root": str(root),
        "executable": sys.executable,
        "argv": argv,
        "cwd": str(cwd),
        "exec_id": exec_id,
        "env": {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows")},
        "budget": 5,
        "timeout_seconds": 30,
    }
    s.update(over)
    return s


def _init(tmp_path, spec):
    v = ecg_spec.validate_authorization(spec)
    budget_ledger.init_namespace(
        spec["evidence_root"], spec["authorization_id"], v["digest"], spec["budget"]
    )
    return v


def _ns_dir(spec):
    v = ecg_spec.validate_authorization(spec)
    return budget_ledger.namespace_dir(
        spec["evidence_root"], spec["authorization_id"], v["digest"]
    )


class TestPublicationPrimitives:
    def test_publish_final_commits_and_verifies(self, tmp_path):
        root = str(tmp_path)
        dest_dir = tmp_path / "d"
        dest_dir.mkdir()
        tmp = publication.create_temp(str(dest_dir), "t-", b"payload", 100)
        dest = str(dest_dir / "final.bin")
        rec = publication.publish_final(tmp, dest, root)
        assert rec["size"] == 7
        assert open(dest, "rb").read() == b"payload"
        assert publication.verify_identity(dest, rec["sha256"], rec["size"])

    def test_existing_destination_conflict_preserves(self, tmp_path):
        root = str(tmp_path)
        dest_dir = tmp_path / "d2"
        dest_dir.mkdir()
        dest = dest_dir / "final.bin"
        dest.write_bytes(b"ORIGINAL")
        tmp = publication.create_temp(str(dest_dir), "t-", b"new", 100)
        with pytest.raises(publication.PublicationConflict):
            publication.publish_final(tmp, str(dest), root)
        assert dest.read_bytes() == b"ORIGINAL"

    def test_create_temp_bounded(self, tmp_path):
        with pytest.raises(publication.PublicationRefused):
            publication.create_temp(str(tmp_path), "t-", b"x" * 64, 10)

    def test_verify_identity_mismatch_detected(self, tmp_path):
        f = tmp_path / "f.bin"
        f.write_bytes(b"abc")
        assert not publication.verify_identity(str(f), "0" * 64, 3)
        assert not publication.verify_identity(str(f), "0" * 64, 99)

    def test_reparse_junction_refused(self, tmp_path):
        real_dir = tmp_path / "real"
        real_dir.mkdir()
        junc = tmp_path / "junc"
        r = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(junc), str(real_dir)],
            capture_output=True,
        )
        if r.returncode != 0:
            pytest.fail("junction creation unavailable in this environment")
        dest = str(junc / "f.bin")
        tmp = publication.create_temp(str(tmp_path), "t-", b"x", 10)
        with pytest.raises(publication.PublicationRefused):
            publication.publish_final(tmp, dest, str(tmp_path))

    def test_outside_root_containment_refused(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        tmp = publication.create_temp(str(root), "t-", b"x", 10)
        with pytest.raises(publication.PublicationRefused):
            publication.publish_final(tmp, str(outside / "f.bin"), str(root))


class TestPublicationConcurrency:
    def test_concurrent_same_dest_exactly_one_wins(self, tmp_path):
        root = str(tmp_path)
        dest = str(tmp_path / "final.bin")
        results = {"win": 0, "conflict": 0}
        errors = []
        guard = threading.Lock()

        def worker(i):
            try:
                tmp = publication.create_temp(
                    str(tmp_path), f"w{i}-", f"data-{i}".encode(), 100
                )
                publication.publish_final(tmp, dest, root)
                with guard:
                    results["win"] += 1
            except publication.PublicationConflict:
                with guard:
                    results["conflict"] += 1
            except publication.PublicationError as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        assert results["win"] == 1
        assert results["conflict"] == 7
        assert not errors
        assert open(dest, "rb").read().startswith(b"data-")

    def test_reservation_publish_conflict(self, tmp_path):
        root = str(tmp_path)
        dest = str(tmp_path / "r.json")
        t1 = publication.create_temp(str(tmp_path), "a-", b"1", 10)
        t2 = publication.create_temp(str(tmp_path), "b-", b"2", 10)
        publication.publish_final(t1, dest, root)
        with pytest.raises(publication.PublicationConflict):
            publication.publish_final(t2, dest, root)
        assert open(dest, "rb").read() == b"1"


class TestTerminalPublication:
    def test_partial_custody_stdout_kept_stderr_conflict(self, tmp_path):
        spec = _spec(
            tmp_path,
            [
                "-c",
                "import sys;sys.stdout.write('OUT');sys.stderr.write('ERR')",
            ],
        )
        _init(tmp_path, spec)
        # Pre-occupy the stderr destination to force a publication
        # conflict on that artifact only.
        ns = _ns_dir(spec)
        os.makedirs(os.path.join(ns, "outputs", "exec-1"), exist_ok=True)
        with open(os.path.join(ns, "outputs", "exec-1", "stderr"), "wb") as f:
            f.write(b"PREEXISTING")
        r = ecg_runner.execute(spec)
        d = r["dispositions"]
        assert d["output_custody"] == "PARTIAL"
        outs = [o for o in r["artifacts"]["outputs"] if o["path"].endswith("stdout")]
        assert len(outs) == 1
        assert open(outs[0]["path"], "rb").read() == b"OUT"
        assert d["publication"] == "COMMITTED"

    def test_terminal_requires_verified_outputs(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        r = ecg_runner.execute(spec)
        term = json.loads(
            open(r["artifacts"]["terminal"]["path"], encoding="utf-8").read()
        )
        assert len(term["artifacts"]["outputs"]) == 2
        for o in term["artifacts"]["outputs"]:
            assert len(o["sha256"]) == 64
            assert publication.verify_identity(o["path"], o["sha256"], o["size"])

    def test_post_publish_verify_failure_recorded(self, tmp_path):
        root = str(tmp_path)
        dest_dir = tmp_path / "vd"
        dest_dir.mkdir()
        tmp = publication.create_temp(str(dest_dir), "t-", b"data", 100)
        dest = str(dest_dir / "f.bin")
        orig = publication.verify_identity
        publication.verify_identity = lambda *a, **k: False
        try:
            with pytest.raises(publication.PublicationRefused):
                publication.publish_final(tmp, dest, root)
        finally:
            publication.verify_identity = orig
        # Published bytes are preserved; the failure is recorded, not
        # silently corrected or rolled back.
        assert open(dest, "rb").read() == b"data"

    def test_terminal_failure_preserves_artifacts(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "import sys;sys.stdout.write('O')"])
        _init(tmp_path, spec)
        ns = _ns_dir(spec)
        with open(os.path.join(ns, "terminal", "exec-1.json"), "w") as f:
            json.dump({"occupied": True}, f)
        r = ecg_runner.execute(spec)
        d = r["dispositions"]
        assert d["execution"] == "OBSERVED_EXIT"
        assert d["publication"] == "FAILED"
        outs = r["artifacts"]["outputs"]
        assert len(outs) == 2
        for o in outs:
            assert os.path.lexists(o["path"])


class TestEvidenceAccounting:
    def test_capacity_counts_temp_and_final(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"])
        _init(tmp_path, spec)
        ns = _ns_dir(spec)
        before = budget_ledger.account_namespace(ns)
        # A leftover temp plus a finalized record both count.
        publication.create_temp(ns, "tmp-", b"x" * 100, 1000)
        dest = os.path.join(ns, "receipts", "exec-1.json")
        tmp = publication.create_temp(ns, "r-", b"y" * 50, 1000)
        publication.publish_final(tmp, dest, spec["evidence_root"])
        after = budget_ledger.account_namespace(ns)
        assert after["bytes"] >= before["bytes"] + 150
        assert after["entries"] > before["entries"]

    def test_concurrent_accounting_serialized(self, tmp_path):
        spec = _spec(tmp_path, ["-c", "pass"], budget=4)
        _init(tmp_path, spec)
        outcomes = []

        def res(i):
            s = _spec(tmp_path, ["-c", "pass"], exec_id=f"exec-{i}", budget=4)
            try:
                budget_ledger.reserve(ecg_spec.validate_authorization(s))
                outcomes.append("committed")
            except budget_ledger.LedgerError as e:
                outcomes.append(type(e).__name__)

        threads = [threading.Thread(target=res, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
        assert outcomes.count("committed") == 4
        ns = _ns_dir(spec)
        usage = budget_ledger.account_namespace(ns)
        assert usage["entries"] >= 4
