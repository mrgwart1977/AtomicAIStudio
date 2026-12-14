"""Deterministic regression matrix T01-T48 for CI classifier hardening and
governance-accept. Runs under plain `python scripts/ci/test_ci_governance.py`
(unittest). NOT part of backend pytest collection — zero baseline impact.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import classify  # noqa: E402
import evaluate  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WF = os.path.join(ROOT, ".github", "workflows", "ci.yml")

G = classify.GROUPS


def cls(records, event="pull_request"):
    return classify.classify_files(records, event)


def grp(result):
    return result["groups"]


def ne():
    """needs dict where every expected job ran successfully — including
    the mandatory `changes` prerequisite (real provider shape)."""
    n = {j: {"result": "success"} for j in evaluate.EXPECTED_JOBS}
    n["changes"] = {"result": "success"}
    return n


def prim(**kw):
    base = {"backend": "false", "frontend": "false", "tauri": "false",
            "package": "false", "status": "ok"}
    base.update(kw)
    return base


def files_of(*ps):
    return [(("M", [p])) for p in ps]


class TestClassifier(unittest.TestCase):
    def test_T01_docs_only(self):
        r = cls(files_of("docs/handoff/spec.md", "README.md"))
        self.assertEqual(r["status"], "ok")
        self.assertEqual(grp(r), {g: False for g in G})

    def test_T02_backend(self):
        r = cls(files_of("backend/app/api/foo.py"))
        self.assertTrue(grp(r)["backend"])
        self.assertFalse(grp(r)["frontend"])
        self.assertFalse(grp(r)["tauri"])
        self.assertFalse(grp(r)["package"])

    def test_T03_frontend(self):
        r = cls(files_of("apps/desktop/src/App.tsx"))
        self.assertEqual(grp(r), {"backend": False, "frontend": True,
                                  "tauri": False, "package": False})

    def test_T04_tauri(self):
        r = cls(files_of("apps/desktop/src-tauri/tauri.conf.json"))
        self.assertEqual(grp(r), {"backend": False, "frontend": True,
                                  "tauri": True, "package": True})

    def test_T05_package(self):
        r = cls(files_of("backend/atomic-backend.spec"))
        self.assertEqual(grp(r), {"backend": True, "frontend": False,
                                  "tauri": False, "package": True})

    def test_T06_dependency(self):
        r = cls(files_of("backend/pyproject.toml"))
        self.assertTrue(grp(r)["backend"])
        self.assertTrue(grp(r)["package"])

    def test_T07_workflow(self):
        r = cls(files_of(".github/workflows/ci.yml"))
        self.assertEqual(grp(r), {g: True for g in G})

    def test_T08_classifier_impl(self):
        r = cls(files_of("scripts/ci/classify.py"))
        self.assertEqual(grp(r), {g: True for g in G})

    def test_T09_unknown_path(self):
        r = cls(files_of("newtopdir/something.xyz"))
        self.assertEqual(r["status"], "fallback")
        self.assertIn("unknown-paths", r["fallback_reasons"])
        self.assertEqual(grp(r), {g: True for g in G})

    def test_T10_empty_inventory(self):
        r = cls([])
        self.assertEqual(r["status"], "fallback")
        self.assertIn("empty-inventory", r["fallback_reasons"])
        self.assertEqual(grp(r), {g: True for g in G})

    def test_T14_malformed_output(self):
        _, ok = evaluate.evaluate("pull_request", ["docs/x.md"],
                                  prim(backend="maybe"), ne())
        self.assertFalse(ok)

    def test_T15_missing_output(self):
        _, ok = evaluate.evaluate("pull_request", ["docs/x.md"], {}, ne())
        self.assertFalse(ok)

    def test_T16_rename_into_critical(self):
        r = cls([("R100", ["docs/old.md", "backend/new.py"])])
        self.assertTrue(grp(r)["backend"])

    def test_T17_rename_out_of_critical(self):
        r = cls([("R100", ["backend/old.py", "docs/new.md"])])
        self.assertTrue(grp(r)["backend"])  # old path still applies

    def test_T18_deleted_critical(self):
        r = cls([("D", ["backend/governance/verify.py"])])
        self.assertTrue(grp(r)["backend"])

    def test_T19_cross_rename(self):
        r = cls([("R100", ["apps/desktop/src/a.tsx", "backend/a.py"])])
        self.assertTrue(grp(r)["backend"])
        self.assertTrue(grp(r)["frontend"])

    def test_T20_unusual_chars(self):
        r = cls(files_of("docs/weird name [x] +{y}.md"))
        self.assertEqual(r["status"], "ok")

    def test_T21_unsupported_event(self):
        ind, notes = evaluate.independent_classify(["docs/x.md"], "schedule")
        self.assertEqual(ind, {g: True for g in evaluate.GROUPS})
        self.assertTrue(any("unsupported-event" in n for n in notes))
        r = classify.classify_files([], "schedule")
        self.assertEqual(r["status"], "fallback")  # empty inventory -> fallback

    def test_unknown_status(self):
        r = cls([("X99", ["backend/x.py"])])
        self.assertEqual(r["status"], "fallback")

    def test_dispatch(self):
        ind, notes = evaluate.independent_classify([], "workflow_dispatch")
        self.assertEqual(ind, {g: True for g in evaluate.GROUPS})
        self.assertIn("manual-dispatch", notes)


class TestAggregate(unittest.TestCase):
    def ev(self, event, files, primary, needs,
           run_id="7000000001", run_attempt="1"):
        # Explicit SYNTHETIC local identities — never mistaken for
        # provider-bound evidence (R3-T19).
        return evaluate.evaluate(event, files, primary, needs,
                                 run_id=run_id, run_attempt=run_attempt)

    def test_T22_disagreement(self):
        # primary claims backend=false; evaluator finds backend file
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(), ne())
        self.assertFalse(ok)

    def test_T23_applicable_success(self):
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(backend="true"), ne())
        self.assertTrue(ok)

    def test_T24_applicable_skipped(self):
        n = ne(); n["backend-312"]["result"] = "skipped"
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_T25_applicable_failed(self):
        n = ne(); n["frontend"]["result"] = "failure"
        _, ok = self.ev("pull_request", ["apps/desktop/src/x.tsx"],
                      prim(frontend="true"), n)
        self.assertFalse(ok)

    def test_T26_applicable_cancelled(self):
        n = ne(); n["tauri-check"]["result"] = "cancelled"
        _, ok = self.ev("pull_request", ["apps/desktop/src-tauri/x.rs"],
                      prim(tauri="true", frontend="true"), n)
        self.assertFalse(ok)

    def test_T27_timed_out(self):
        n = ne(); n["backend-314"]["result"] = "timed_out"
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_T28_missing(self):
        n = ne(); del n["package"]
        _, ok = self.ev("pull_request", ["backend/atomic-backend.spec"],
                      prim(backend="true", package="true"), n)
        self.assertFalse(ok)

    def test_T29_nonapplicable_skipped(self):
        n = ne(); n["package"]["result"] = "skipped"
        _, ok = self.ev("pull_request", ["backend/app/x.py"], prim(backend="true"), n)
        self.assertTrue(ok)

    def test_T30_nonapplicable_success(self):
        _, ok = self.ev("pull_request", ["backend/app/x.py"], prim(backend="true"), ne())
        self.assertTrue(ok)

    def test_T31_nonapplicable_failed(self):
        n = ne(); n["package"]["result"] = "failure"
        _, ok = self.ev("pull_request", ["backend/app/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_T32_leg312_missing(self):
        n = ne(); del n["backend-312"]
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_T33_leg314_missing(self):
        n = ne(); del n["backend-314"]
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_T34_one_leg_failed(self):
        n = ne(); n["backend-314"]["result"] = "failure"
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_T35_one_leg_cancelled(self):
        n = ne(); n["backend-312"]["result"] = "cancelled"
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_T36_both_legs(self):
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(backend="true"), ne())
        self.assertTrue(ok)

    def test_T38_empty_result(self):
        n = ne(); n["frontend"]["result"] = None
        _, ok = self.ev("pull_request", ["apps/desktop/src/x.tsx"],
                      prim(frontend="true"), n)
        self.assertFalse(ok)

    def test_T39_push_all_success(self):
        _, ok = self.ev("push", ["docs/x.md"], prim(), ne())
        self.assertTrue(ok)

    def test_T40_push_one_skipped(self):
        n = ne(); n["package"]["result"] = "skipped"
        _, ok = self.ev("push", ["docs/x.md"], prim(), n)
        self.assertFalse(ok)

    def test_T41_push_one_missing(self):
        n = ne(); del n["backend-312"]
        _, ok = self.ev("push", ["docs/x.md"], prim(), n)
        self.assertFalse(ok)

    def test_T42_dependency_failure(self):
        n = ne(); n["backend-312"]["result"] = "failure"
        _, ok = self.ev("pull_request", ["backend/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_T43_fallback_runall(self):
        n = ne(); n["package"]["result"] = "skipped"
        _, ok = self.ev("pull_request", ["weird-dir/x.bin"],
                        prim(backend="true", frontend="true", tauri="true",
                             package="true", status="fallback"), n)
        self.assertFalse(ok)  # fallback => all applicable => skipped package fails

    def test_T44_workflow_change_full(self):
        r = cls(files_of(".github/workflows/ci.yml"))
        self.assertEqual(grp(r), {g: True for g in G})


class TestChangesPrerequisite(unittest.TestCase):
    """BR1-T01..T15 — the changes job's actual conclusion is a mandatory
    aggregate prerequisite (F-CI13). Artifact validity and independent
    reclassification can never substitute for it."""

    def ev(self, files, primary, needs, rid="7000000010", att="1"):
        return evaluate.evaluate("pull_request", files, primary, needs,
                                 run_id=rid, run_attempt=att)

    def ch(self, result="success"):
        n = ne()
        n["changes"]["result"] = result
        return n

    def test_BR1T01_all_success(self):
        res, ok = self.ev(["backend/x.py"], prim(backend="true"), self.ch())
        self.assertTrue(ok)
        self.assertEqual(res["changes"]["result"], "success")

    def test_BR1T02_failed_valid_artifact(self):
        # exact run-48397299003 shape: changes failed AFTER writing a
        # valid classification artifact, all legs green -> still FAIL
        res, ok = self.ev(["backend/x.py"], prim(backend="true"),
                          self.ch("failure"))
        self.assertFalse(ok)
        self.assertIn("changes-not-success:failure", res["failures"])

    def test_BR1T03_failed_clean_reclassification(self):
        res, ok = self.ev(["docs/x.md"], prim(), self.ch("failure"))
        self.assertFalse(ok)
        self.assertIn("changes-not-success:failure", res["failures"])

    def test_BR1T04_cancelled(self):
        res, ok = self.ev(["docs/x.md"], prim(), self.ch("cancelled"))
        self.assertFalse(ok)
        self.assertIn("changes-not-success:cancelled", res["failures"])

    def test_BR1T05_skipped(self):
        res, ok = self.ev(["docs/x.md"], prim(), self.ch("skipped"))
        self.assertFalse(ok)
        self.assertIn("changes-not-success:skipped", res["failures"])

    def test_BR1T06_missing(self):
        n = ne()
        del n["changes"]
        res, ok = self.ev(["docs/x.md"], prim(), n)
        self.assertFalse(ok)
        self.assertIn("missing-changes-result", res["failures"])

    def test_BR1T07_malformed(self):
        n = ne()
        n["changes"] = "success"
        res, ok = self.ev(["docs/x.md"], prim(), n)
        self.assertFalse(ok)
        self.assertIn("malformed-changes-result", res["failures"])

    def test_BR1T08_leg312_failed(self):
        n = self.ch()
        n["backend-312"]["result"] = "failure"
        _, ok = self.ev(["backend/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_BR1T09_leg314_failed(self):
        n = self.ch()
        n["backend-314"]["result"] = "failure"
        _, ok = self.ev(["backend/x.py"], prim(backend="true"), n)
        self.assertFalse(ok)

    def test_BR1T10_applicable_skipped(self):
        n = self.ch()
        n["frontend"]["result"] = "skipped"
        _, ok = self.ev(["apps/desktop/src/x.tsx"], prim(frontend="true"), n)
        self.assertFalse(ok)

    def test_BR1T11_docs_only_legitimate(self):
        n = self.ch()
        for j in evaluate.EXPECTED_JOBS:
            n[j]["result"] = "skipped"
        res, ok = self.ev(["docs/handoff/spec.md"], prim(), n)
        self.assertTrue(ok)

    def test_BR1T12_disagreement(self):
        _, ok = self.ev(["backend/x.py"], prim(), self.ch())
        self.assertFalse(ok)

    def test_BR1T13_malformed_run_identity(self):
        res, ok = self.ev(["backend/x.py"], prim(backend="true"),
                          self.ch(), rid="", att="1")
        self.assertFalse(ok)
        self.assertIn("invalid-run-identity", res["failures"])

    def test_BR1T14_conservative_legs_still_rejected(self):
        # changes fails; every leg ran conservatively and succeeded —
        # aggregate MUST still be rejected
        res, ok = self.ev(["docs/x.md"], prim(), self.ch("failure"))
        self.assertFalse(ok)
        self.assertEqual(res["disposition"], "FAIL")

    def test_BR1T15_full_applicability_preserved(self):
        n = self.ch()
        res, ok = self.ev([".github/workflows/ci.yml"],
                          prim(backend="true", frontend="true",
                               tauri="true", package="true"), n)
        self.assertTrue(ok)
        self.assertEqual(res["disposition"], "PASS")


class TestWorkflowStatic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wf = open(WF, encoding="utf-8").read()

    def test_T45_check_names(self):
        for leg in ('name: "backend (3.12)"', 'name: "backend (3.14)"'):
            self.assertIn(leg, self.wf)
        self.assertIn("governance-accept:", self.wf)

    def test_T46_sha_pinning(self):
        import re
        uses = re.findall(r"uses: (\S+)", self.wf)
        self.assertTrue(uses)
        for u in uses:
            self.assertRegex(u, r"@[0-9a-f]{40}$")

    def test_T47_permissions(self):
        self.assertIn("contents: read", self.wf)
        self.assertNotIn("pull_request_target", self.wf)

    def test_aggregate_condition(self):
        self.assertIn("if: always() && !cancelled()", self.wf)
        # REHP-3-A2 (F-2-627): aggregate acceptance depends on BOTH union
        # jobs explicitly — an applicable union failure/cancellation/skip
        # produces aggregate non-success.
        self.assertIn(
            "needs: [changes, backend-312, backend-312-union, backend-314, "
            "backend-314-union, frontend, tauri-check, package]", self.wf)
        self.assertIn("Union results (enforce)", self.wf)
        self.assertIn("needs.backend-312-union.result", self.wf)
        self.assertIn("needs.backend-314-union.result", self.wf)

    def test_status_output_declared(self):
        # needs.changes.outputs.* exposes ONLY declared outputs; an
        # undeclared status output -> evaluator sees malformed-status -> FAIL.
        self.assertIn("status: ${{ steps.diff.outputs.status }}", self.wf)

    def test_union_gate_semantics(self):
        # REHP-3-A2 (F-2-627): every applicable union result that is not
        # "success" — failure, cancelled, timed_out, unexpected skip or a
        # missing/contradictory result — reaches the enforced exit-1 branch;
        # only the classifier-inapplicable case accepts skipped results.
        acc = self.wf.split("governance-accept:")[1]
        gate = acc.split("Union results (enforce)")[1].split("- name:")[0]
        self.assertIn('if [ "${{ github.event_name }}" = "pull_request" ]',
                      gate)
        self.assertIn('"${{ needs.changes.outputs.backend }}" = "false"',
                      gate)
        self.assertIn('if $applicable; then', gate)
        self.assertIn('[ "$u312" != "success" ]', gate)
        self.assertIn('[ "$u314" != "success" ]', gate)
        self.assertIn('"skipped"', gate)
        self.assertGreaterEqual(gate.count("exit 1"), 2)
        # applicability: union result other than skipped|success when
        # backend is inapplicable is itself a violation
        self.assertIn('"success"', gate.split("else")[1])
        # packaging cannot qualify after an applicable union failure
        import re
        pkg = re.search(
            r"\n  package:\n(.*?)(?=\n  [a-z][a-z0-9_-]*:\n|\Z)",
            self.wf, re.DOTALL).group(1)
        self.assertIn("needs: [changes, backend-312, backend-312-union]",
                      pkg)
        self.assertIn('if ($u -ne "success")', pkg)
        self.assertIn("backend-312-union result:", pkg)
        # package gates its reference steps on the union result, and a
        # fully-skipped backend stays the legitimate inapplicable path
        self.assertIn('if ($m -eq "skipped" -and $u -eq "skipped")', pkg)
        self.assertIn("needs.backend-312-union.result == 'success'", pkg)


class TestContract(unittest.TestCase):
    def test_T48_schema(self):
        r = cls(files_of("docs/x.md"))
        for k in ("schema", "event", "status", "fallback_reasons",
                  "file_count", "files", "unknown_paths", "groups"):
            self.assertIn(k, r)
        self.assertEqual(r["schema"], "ci-classify/v1")
        res, _ = evaluate.evaluate("push", ["docs/x.md"], prim(), ne(),
                                   run_id="7000000002", run_attempt="3")
        for k in ("schema", "event", "run_id", "run_attempt",
                  "disposition", "jobs", "failures"):
            self.assertIn(k, res)
        self.assertEqual(res["schema"], "ci-accept/v2")
        self.assertEqual(res["run_id"], "7000000002")
        self.assertEqual(res["run_attempt"], "3")
        self.assertEqual(res["disposition"], "PASS")


# T11/T12/T13 (retrieval failure modes) exercised via retrieve_* error paths
class TestRetrieval(unittest.TestCase):
    def test_T11_unresolvable_base(self):
        files, err = evaluate.retrieve_files(".", "0" * 40, "")
        self.assertIsNone(files)
        self.assertEqual(err, "unresolvable-base")

    def test_T13_diff_failed(self):
        files, err = evaluate.retrieve_files(".", "f" * 40, "e" * 40)
        self.assertIsNone(files)
        self.assertEqual(err, "diff-failed")


class TestInventoryCompleteness(unittest.TestCase):
    """T12 / R3-T01..T09 — malformed or incomplete records can never
    silently vanish or produce an apparently valid classification."""

    def test_T12_pathless_record(self):  # R3-T02
        r = cls([("M", [])])
        self.assertEqual(r["status"], "fallback")
        self.assertTrue(any("incomplete-record" in x for x in r["fallback_reasons"]))
        self.assertEqual(grp(r), {g: True for g in G})

    def test_T12_empty_path_value(self):  # R3-T03
        r = cls([("M", [""]), ("M", ["   "])])
        self.assertEqual(r["status"], "fallback")
        self.assertTrue(any("incomplete-record" in x for x in r["fallback_reasons"]))

    def test_T12_incomplete_rename(self):  # R3-T04
        r = cls([("R100", ["backend/new.py"])])
        self.assertEqual(r["status"], "fallback")
        self.assertTrue(any("incomplete-rename" in x for x in r["fallback_reasons"]))

    def test_T12_incomplete_copy(self):  # R3-T05
        r = cls([("C75", ["apps/desktop/x.ts"])])
        self.assertEqual(r["status"], "fallback")
        self.assertTrue(any("incomplete-rename" in x for x in r["fallback_reasons"]))

    def test_T12_invalid_arity(self):  # R3-T06
        r = cls([("M", ["backend/a.py", "backend/b.py"])])
        self.assertEqual(r["status"], "fallback")
        self.assertTrue(any("incomplete-record" in x for x in r["fallback_reasons"]))

    def test_T12_truncated_boundary(self):  # R3-T07
        r = cls([("R", ["a.py", "b.py"]), ("", ["x.py"])])
        self.assertEqual(r["status"], "fallback")
        self.assertTrue(any("bad-score" in x or "missing-status" in x
                            for x in r["fallback_reasons"]))

    def test_T12_mixed_valid_malformed(self):  # R3-T08
        r = cls(files_of("docs/x.md") + [("M", [])])
        self.assertEqual(r["status"], "fallback")
        self.assertEqual(grp(r), {g: True for g in G})

    def test_T12_malformed_evaluator(self):  # R3-T11
        files, err = evaluate.all_paths_from_records([("M", [])])
        self.assertIsNone(files)
        self.assertIn("malformed-record", err)
        files, err = evaluate.all_paths_from_records([("R100", ["a.py"])])
        self.assertIsNone(files)
        self.assertIn("malformed-record", err)
        files, err = evaluate.all_paths_from_records([("Z", ["x.py"])])
        self.assertIsNone(files)
        self.assertIn("unknown-status", err)


class TestExecutionIdentity(unittest.TestCase):
    """T37-arch / R3-T13..T19 — in-record run/attempt binding (ci-accept/v2)."""

    def test_R3T13_valid_identities(self):
        res, ok = self.ev2("pull_request", ["docs/x.md"], prim(), ne(),
                           "123456", "2")
        self.assertEqual(res["run_id"], "123456")
        self.assertEqual(res["run_attempt"], "2")

    def ev2(self, event, files, primary, needs, run_id, run_attempt):
        return evaluate.evaluate(event, files, primary, needs,
                                 run_id=run_id, run_attempt=run_attempt)

    def test_R3T14_missing_run(self):
        res, ok = self.ev2("pull_request", ["docs/x.md"], prim(), ne(), "", "1")
        self.assertFalse(ok)
        self.assertIn("invalid-run-identity", res["failures"])
        res, ok = self.ev2("pull_request", ["docs/x.md"], prim(), ne(), None, "1")
        self.assertFalse(ok)

    def test_R3T15_missing_attempt(self):
        res, ok = self.ev2("pull_request", ["docs/x.md"], prim(), ne(), "1", "")
        self.assertFalse(ok)
        self.assertIn("invalid-attempt-identity", res["failures"])

    def test_R3T16_malformed_run(self):
        res, ok = self.ev2("pull_request", ["docs/x.md"], prim(), ne(), "abc", "1")
        self.assertFalse(ok)
        self.assertIn("invalid-run-identity", res["failures"])

    def test_R3T17_malformed_attempt(self):
        res, ok = self.ev2("pull_request", ["docs/x.md"], prim(), ne(), "1", "x.y")
        self.assertFalse(ok)
        self.assertIn("invalid-attempt-identity", res["failures"])

    def test_R3T18_nonpositive(self):
        res, ok = self.ev2("pull_request", ["docs/x.md"], prim(), ne(), "0", "-2")
        self.assertFalse(ok)
        self.assertIn("invalid-run-identity", res["failures"])
        self.assertIn("invalid-attempt-identity", res["failures"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
