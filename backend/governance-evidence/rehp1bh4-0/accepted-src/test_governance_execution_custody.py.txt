"""REHP-1B-H3-I execution custody regression: invocation occurrences,
actual process-exit observation, orthogonal output custody, components,
associations, terminal critical-section separation. Tier-2 governance
infrastructure tests — isolated synthetic fixtures only.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time

import pytest

from governance import budget_ledger, ecg_runner, ecg_spec
from governance import execution_custody as cust
from governance import lineage as _lineage


def _root(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir(exist_ok=True)
    return str(root)


def _cwd(tmp_path):
    d = tmp_path / "cwd"
    d.mkdir(exist_ok=True)
    return str(d)


def _v2spec(tmp_path, argv=None, exec_id="exec-1", root_id="lin-cus",
            **over):
    s = {
        "schema": "ecg-spec/v2",
        "authorization_id": "auth-cus",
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


def _v1spec(tmp_path, argv=None, exec_id="exec-1", **over):
    s = {
        "schema": "ecg-spec/v1",
        "authorization_id": "auth-cus",
        "evidence_root": _root(tmp_path),
        "executable": sys.executable,
        "argv": argv if argv is not None else ["-c", "pass"],
        "cwd": _cwd(tmp_path),
        "exec_id": exec_id,
        "env": {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows")},
        "budget": 5,
        "timeout_seconds": 30,
    }
    s.update(over)
    return s


def _v2setup(tmp_path, spec, root_id="lin-cus"):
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
            root, spec["authorization_id"], v["digest"],
            budget=spec["budget"]
        )
    return v


def _ns(tmp_path, spec):
    v = ecg_spec.validate_authorization(spec)
    return budget_ledger.namespace_dir(
        _root(tmp_path), spec["authorization_id"], v["digest"]
    )


def _read(path):
    return json.loads(open(path, "rb").read().decode("utf-8"))


class TestOccurrence:
    def test_occurrence_published_on_reserve(self, tmp_path):
        spec = _v2spec(tmp_path)
        v = _v2setup(tmp_path, spec)
        budget_ledger.reserve(v)
        ns = _ns(tmp_path, spec)
        rec = _read(os.path.join(ns, "occurrences", "exec-1.json"))
        assert rec["schema"] == cust.OCCURRENCE_SCHEMA
        assert rec["exec_id"] == "exec-1"
        assert rec["component_id"] == "primary"
        assert rec["root_id"] == "lin-cus"
        assert rec["authorization_id"] == "auth-cus"
        assert rec["reservation_path"].endswith(
            os.path.join("reservations", "exec-1.json")
        )
        assert rec["sequence"] == 1

    def test_no_occurrence_for_v1_spec(self, tmp_path):
        spec = _v1spec(tmp_path)
        v = ecg_spec.validate_authorization(spec)
        budget_ledger.init_namespace(
            _root(tmp_path), "auth-cus", v["digest"], budget=5
        )
        budget_ledger.reserve(v)
        ns = _ns(tmp_path, spec)
        assert not os.path.isdir(os.path.join(ns, "occurrences"))

    def test_components_published_on_reserve(self, tmp_path):
        spec = _v2spec(
            tmp_path,
            components=[{"component_id": "fmt", "role": "reporting"}],
        )
        v = _v2setup(tmp_path, spec)
        budget_ledger.reserve(v)
        ns = _ns(tmp_path, spec)
        rec = _read(
            os.path.join(ns, "components", "exec-1-fmt.json")
        )
        assert rec["role"] == "reporting"
        assert rec["authority"] is None
        assert rec["sequence"] == 2


class TestComponentValidation:
    def test_components_under_v1_rejected(self, tmp_path):
        s = _v1spec(
            tmp_path, components=[{"component_id": "a", "role": "reporting"}]
        )
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_unknown_component_fields_rejected(self, tmp_path):
        s = _v2spec(
            tmp_path,
            components=[{"component_id": "a", "role": "reporting", "x": 1}],
        )
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_authorized_component_requires_authority(self, tmp_path):
        s = _v2spec(
            tmp_path,
            components=[{"component_id": "a", "role": "authorized-component"}],
        )
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)

    def test_duplicate_component_id_rejected(self, tmp_path):
        s = _v2spec(
            tmp_path,
            components=[
                {"component_id": "a", "role": "reporting"},
                {"component_id": "a", "role": "reporting"},
            ],
        )
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(s)


class TestExitObservation:
    def test_success_exit_observed(self, tmp_path):
        spec = _v2spec(tmp_path, ["-c", "pass"])
        _v2setup(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["exit_code"] == 0
        ns = _ns(tmp_path, spec)
        rec = _read(os.path.join(ns, "exit_observations", "exec-1.json"))
        assert rec["method"] == "proc-returncode"
        assert rec["value"] == 0
        assert rec["value_state"] == "observed"

    def test_failed_launch_creation_failure(self, tmp_path):
        spec = _v2spec(tmp_path, ["-c", "pass"])
        spec["executable"] = str(tmp_path / "not-an-exe.txt")
        (tmp_path / "not-an-exe.txt").write_text("x")
        _v2setup(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["dispositions"]["execution"] in (
            "FAILED_TO_LAUNCH", "REFUSED"
        )
        ns = _ns(tmp_path, spec)
        rec = _read(os.path.join(ns, "exit_observations", "exec-1.json"))
        assert rec["method"] == "creation-failed"
        assert rec["value_state"] == "not-applicable"

    def test_timeout_terminated_observation(self, tmp_path):
        spec = _v2spec(
            tmp_path, ["-c", "import time;time.sleep(60)"],
            timeout_seconds=1,
        )
        _v2setup(tmp_path, spec)
        r = ecg_runner.execute(spec)
        assert r["dispositions"]["execution"] == "TIMEOUT"
        ns = _ns(tmp_path, spec)
        rec = _read(os.path.join(ns, "exit_observations", "exec-1.json"))
        assert rec["method"] in ("terminated", "timeout-observed")
        assert rec["value_state"] == "observed"


class TestOutputCapture:
    def test_complete_capture_dimensions(self, tmp_path):
        spec = _v2spec(
            tmp_path,
            ["-c", "import sys;sys.stdout.write('abc');sys.stderr.write('xy')"],
        )
        _v2setup(tmp_path, spec)
        ecg_runner.execute(spec)
        ns = _ns(tmp_path, spec)
        rec = _read(os.path.join(ns, "captures", "exec-1.json"))
        out = rec["streams"]["stdout"]
        assert out["completeness"] == "complete"
        assert out["termination"] == "eof-clean"
        assert out["observed_bytes"] == 3
        assert out["retained_bytes"] == 3
        assert out["omitted_bytes"] is None
        assert out["sha256"]
        assert rec["streams"]["stderr"]["observed_bytes"] == 2

    def test_truncated_capture_declared(self, tmp_path):
        spec = _v2spec(
            tmp_path,
            ["-c", "import sys;sys.stdout.write('x'*99999)"],
            limits={"stdout_bytes": 100},
        )
        _v2setup(tmp_path, spec)
        ecg_runner.execute(spec)
        ns = _ns(tmp_path, spec)
        rec = _read(os.path.join(ns, "captures", "exec-1.json"))
        out = rec["streams"]["stdout"]
        assert out["completeness"] == "bounded-truncated-declared"
        assert out["observed_bytes"] == 100
        assert out["omitted_bytes"] is None

    def test_restricted_sensitivity_low_entropy_withheld(self, tmp_path):
        spec = _v2spec(
            tmp_path,
            ["-c", "import sys;sys.stdout.write('aaaa')"],
            sensitivity={"restricted_output": True},
        )
        _v2setup(tmp_path, spec)
        ecg_runner.execute(spec)
        ns = _ns(tmp_path, spec)
        rec = _read(os.path.join(ns, "captures", "exec-1.json"))
        out = rec["streams"]["stdout"]
        assert out["sensitivity"] == "restricted"


class TestTerminalV2AndSequence:
    def test_terminal_v2_custody_block(self, tmp_path):
        spec = _v2spec(tmp_path, ["-c", "pass"])
        _v2setup(tmp_path, spec)
        ecg_runner.execute(spec)
        ns = _ns(tmp_path, spec)
        t = _read(os.path.join(ns, "terminal", "exec-1.json"))
        assert t["schema"] == "ecg-terminal/v2"
        c = t["custody"]
        assert c["occurrence"].endswith("exec-1.json")
        assert c["exit_observation"]
        assert c["capture"]
        assert c["terminal_scope"] == "evidence-preservation"
        assert os.path.lexists(
            os.path.join(ns, "receipts", "exec-1.json")
        )

    def test_v1_terminal_schema_preserved(self, tmp_path):
        spec = _v1spec(tmp_path, ["-c", "pass"])
        v = ecg_spec.validate_authorization(spec)
        budget_ledger.init_namespace(
            _root(tmp_path), "auth-cus", v["digest"], budget=5
        )
        ecg_runner.execute(spec)
        ns = _ns(tmp_path, spec)
        t = _read(os.path.join(ns, "terminal", "exec-1.json"))
        assert t["schema"] == "ecg-terminal/v1"
        assert "custody" not in t

    def test_sequence_monotonic_across_records(self, tmp_path):
        spec = _v2spec(tmp_path, ["-c", "pass"])
        _v2setup(tmp_path, spec)
        ecg_runner.execute(spec)
        ns = _ns(tmp_path, spec)
        occ = _read(os.path.join(ns, "occurrences", "exec-1.json"))
        ex = _read(os.path.join(ns, "exit_observations", "exec-1.json"))
        cap = _read(os.path.join(ns, "captures", "exec-1.json"))
        assert occ["sequence"] == 1
        assert ex["sequence"] < cap["sequence"]
        assert ex["sequence"] >= 2


class TestPostAuthorityAndLocking:
    def test_stop_engagement_during_running_process(self, tmp_path):
        # Deterministic child-alive synchronization: the child emits a
        # readiness marker, then waits behind a release barrier; the stop
        # is engaged only after both the durable launch record and the
        # child readiness marker are observed - the child is provably
        # alive (still blocked on the barrier) when the stop commits.
        marker = tmp_path / "child-ready.txt"
        release = tmp_path / "child-release.txt"
        script = (
            "import os, sys, time\n"
            "with open(sys.argv[1], 'w') as f:\n"
            "    f.write('ready')\n"
            "end = time.time() + 30\n"
            "while not os.path.exists(sys.argv[2]) and time.time() < end:\n"
            "    time.sleep(0.05)\n"
        )
        spec = _v2spec(
            tmp_path, ["-c", script, str(marker), str(release)]
        )
        _v2setup(tmp_path, spec)
        ns = _ns(tmp_path, spec)
        launch_rec = os.path.join(ns, "launches", "exec-1.json")

        box = {}

        def run():
            box["r"] = ecg_runner.execute(spec)

        t = threading.Thread(target=run, daemon=True)
        t.start()
        deadline = time.time() + 30
        while not (marker.exists() and os.path.lexists(launch_rec)):
            assert time.time() < deadline, "child readiness/launch not observed"
            assert t.is_alive(), "execute thread ended before child alive"
            time.sleep(0.05)

        # Child demonstrably alive and launch committed: engage the stop.
        _lineage.engage_stop(
            _root(tmp_path), "lin-cus", "stop-run", "lineage", "owner"
        )
        # Committed stop is durable; the running child is not terminated.
        assert len(_lineage.load_stops(_root(tmp_path), "lin-cus")) == 1
        assert t.is_alive() and not release.exists()

        release.write_text("go")
        t.join(timeout=30)
        assert not t.is_alive(), "execute thread did not finish"
        r = box["r"]
        assert r["exit_code"] == 0
        assert r["dispositions"]["execution"] == "OBSERVED_EXIT"
        # Complete custody chain for the already-authorized execution.
        for sub in ("occurrences", "exit_observations", "captures",
                    "terminal", "receipts"):
            assert os.path.lexists(
                os.path.join(ns, sub, "exec-1.json")
            ), sub
        term = _read(os.path.join(ns, "terminal", "exec-1.json"))
        assert term["schema"] == "ecg-terminal/v2"
        # Latch persists: a subsequent ordinary launch is refused at the
        # reservation stop-coverage latch (spec2's namespace is properly
        # initialized so the refusal is exercised inside reserve()).
        spec2 = _v2spec(tmp_path, exec_id="exec-2")
        _v2setup(tmp_path, spec2)
        r2 = ecg_runner.execute(spec2)
        assert r2["dispositions"]["reservation"] == "REFUSED"
        assert "StopEngaged" in " ".join(r2["errors"])

    def test_terminal_custody_published_after_stop(self, tmp_path):
        spec = _v2spec(tmp_path, ["-c", "pass"])
        _v2setup(tmp_path, spec)
        _lineage.engage_stop(
            _root(tmp_path), "lin-cus", "stop-pre", "lineage", "owner"
        )
        ns = _ns(tmp_path, spec)
        # Evidence-preservation scope: custody publishes without fresh
        # authority and without resolving anything.
        seq = cust.next_sequence(ns, "exec-1")
        pub = cust.publish_exit_observation(
            ns, "exec-1", "unavailable", None, "unknown", seq,
            os.path.realpath(_root(tmp_path)),
        )
        assert pub["status"] == "committed"

    def test_custody_publish_does_not_need_root_lock(self, tmp_path):
        spec = _v2spec(tmp_path, ["-c", "pass"])
        _v2setup(tmp_path, spec)
        ns = _ns(tmp_path, spec)
        root_real = os.path.realpath(_root(tmp_path))
        root_lock = budget_ledger.NamespaceLock(
            ns, lock_path=_lineage.root_lock_path(root_real, "lin-cus")
        )
        root_lock.acquire()
        try:
            seq = cust.next_sequence(ns, "exec-1")
            pub = cust.publish_exit_observation(
                ns, "exec-1", "unavailable", None, "unknown", seq,
                root_real,
            )
            assert pub["status"] == "committed"
        finally:
            root_lock.release()


class TestCustodyPrimitives:
    def test_identical_existing_verified_noop(self, tmp_path):
        spec = _v2spec(tmp_path)
        ns = _ns(tmp_path, spec)
        root_real = os.path.realpath(_root(tmp_path))
        record = {"schema": cust.ASSOCIATION_SCHEMA,
                  "association_id": "a-1", "exec_id": "exec-1",
                  "subject": {"family": "x", "id": "y", "sha256": "0" * 64},
                  "event_kind": "observed", "event_utc": 1.0,
                  "clock_domain": "system", "uncertainty_s": None,
                  "source": None, "note": None, "sequence": 1}
        dest = os.path.join(ns, "associations", "a-1.json")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        p1 = cust._publish(dest, record, root_real)
        assert p1["status"] == "committed"
        p2 = cust._publish(dest, record, root_real)
        assert p2["status"] == "verified-identical"

    def test_conflicting_existing_refused(self, tmp_path):
        spec = _v2spec(tmp_path)
        ns = _ns(tmp_path, spec)
        root_real = os.path.realpath(_root(tmp_path))
        dest = os.path.join(ns, "associations", "a-1.json")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        cust._publish(dest, {"schema": cust.ASSOCIATION_SCHEMA,
                             "association_id": "a-1", "exec_id": "e",
                             "sequence": 1}, root_real)
        with pytest.raises(cust.CustodyConflict):
            cust._publish(dest, {"schema": cust.ASSOCIATION_SCHEMA,
                                 "association_id": "a-1", "exec_id": "e2",
                                 "sequence": 1}, root_real)

    def test_corrupt_custody_record_fail_closed(self, tmp_path):
        spec = _v2spec(tmp_path)
        ns = _ns(tmp_path, spec)
        d = os.path.join(ns, "occurrences")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "exec-1.json"), "wb") as f:
            f.write(b"{not json")
        with pytest.raises(cust.CustodyCorrupt):
            cust.custody_record_count(ns, "exec-1")

    def test_headroom_constant_six_classes(self):
        assert budget_ledger.MANDATORY_HEADROOM_BYTES == 6 * 65536

    def test_association_subject_validation(self, tmp_path):
        spec = _v2spec(tmp_path)
        ns = _ns(tmp_path, spec)
        with pytest.raises(cust.CustodyError):
            cust.publish_association(
                ns, "a-1", {"family": "x"}, "accepted", 1,
                os.path.realpath(_root(tmp_path)),
            )

    def test_uncertainty_null_or_nonneg(self, tmp_path):
        spec = _v2spec(tmp_path)
        ns = _ns(tmp_path, spec)
        root_real = os.path.realpath(_root(tmp_path))
        pub = cust.publish_association(
            ns, "a-u1",
            {"family": "f", "id": "i", "sha256": "0" * 64},
            "observed", 1, root_real, uncertainty_s=3700,
        )
        assert pub["status"] == "committed"
        with pytest.raises(cust.CustodyError):
            cust.publish_association(
                ns, "a-u2",
                {"family": "f", "id": "i", "sha256": "0" * 64},
                "observed", 2, root_real, uncertainty_s=-1,
            )


# ---------------------------------------------------------------------------
# REHP-1B-H3-I-R3 additions: ECG-R14-amend components canonical aggregate
# bound (<= 4,096 encoded bytes). Boundary-exact construction, oversize
# refusal at validation (before reservation/launch/side effects).
# ---------------------------------------------------------------------------


def _components_to(target):
    """Build a normalized component list whose canonical encoding is
    exactly `target` bytes. Deterministic; 16 authorized-component
    entries (the validation cap) with _ID_RE-valid padding."""
    comps = [
        {
            "component_id": "c%02d" % i,
            "role": "authorized-component",
            "authority": {
                "authorization_id": "a%02d" % i,
                "authorization_digest": "0" * 64,
            },
        }
        for i in range(16)
    ]
    gap = target - len(ecg_spec.canonical_encode(comps))
    assert gap >= 0, gap
    for comp in comps:
        if gap == 0:
            break
        pad = min(gap, 120)
        comp["component_id"] += "x" * pad
        gap -= pad
    assert gap == 0
    return comps


class TestComponentsAggregateGuard:
    def test_boundary_4096_accepted(self, tmp_path):
        comps = _components_to(4096)
        assert len(ecg_spec.canonical_encode(comps)) == 4096
        spec = _v2spec(tmp_path, components=comps)
        v = ecg_spec.validate_authorization(spec)
        assert len(v["spec"]["components"]) == len(comps)

    def test_oversize_4097_refused(self, tmp_path):
        comps = _components_to(4097)
        assert len(ecg_spec.canonical_encode(comps)) == 4097
        spec = _v2spec(tmp_path, components=comps)
        with pytest.raises(ecg_spec.SpecRejected):
            ecg_spec.validate_authorization(spec)

    def test_oversize_refused_before_reservation(self, tmp_path):
        comps = _components_to(4100)
        spec = _v2spec(tmp_path, components=comps)
        r = ecg_runner.execute(spec)
        assert r["exit_code"] is None
        assert r["dispositions"]["authorization"] == "REFUSED"
        assert "authorization refused" in " ".join(r["errors"])
        root = _root(tmp_path)
        assert os.listdir(root) == []
