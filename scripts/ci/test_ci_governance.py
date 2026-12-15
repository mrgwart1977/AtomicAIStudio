"""Deterministic regression matrix T01-T48 for CI classifier hardening and
governance-accept. Runs under plain `python scripts/ci/test_ci_governance.py`
(unittest). NOT part of backend pytest collection — zero baseline impact.
"""
import hashlib
import json
import os
import re
import sys
import tempfile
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


BACKEND = os.path.join(ROOT, "backend")
sys.path.insert(0, BACKEND)
import governance.environment as _genv  # noqa: E402
import governance.partition_verify as _gpv  # noqa: E402


class _DownloadError(Exception):
    """Fake `gh run download` failure — nonzero exit equivalent."""


def _wf_download_contract(job_key):
    """Extract the ACTUAL committed download-command contract for one union
    job from .github/workflows/ci.yml: the literal artifact-name list of the
    environment/dependency loop and its `-D` destination template. This is
    command-to-test traceability — the test executes the same artifact
    inventory and destination expression the workflow carries."""
    wf = open(WF, encoding="utf-8").read()
    job = re.search(r"\n  %s:\n(.*?)(?=\n  [a-z][a-z0-9_-]*:\n|\Z)" % job_key,
                    wf, re.DOTALL).group(1)
    step = job.split("Download shard evidence and environment records")[1]
    names = re.findall(
        r'"((?:environment-identity|dep-enforcement)-backend-3\d\d-shard-\d'
        r'-\$\{\{ github\.run_id \}\}-\$\{\{ github\.run_attempt \}\})"',
        step)
    dest = re.findall(
        r'gh run download .*? -n "\$n" -D ("?[^"\n]+"?)', step)
    return {"names": names, "dest_template": dest[-1] if dest else None,
            "step": step}


def _fake_gh_download(store, artifact, dest):
    """Faithful `gh run download -n <artifact> -D <dest>` semantics as
    observed at provider: the artifact zip's members are extracted FLAT into
    <dest>; a member whose path already exists fails extraction
    ('file exists'); an unknown artifact name fails the download."""
    if artifact not in store:
        raise _DownloadError("artifact not found: %s" % artifact)
    os.makedirs(dest, exist_ok=True)
    for member, data in store[artifact].items():
        p = os.path.join(dest, member)
        if os.path.exists(p):
            raise _DownloadError(
                'error extracting "%s": file exists' % member)
        os.makedirs(os.path.dirname(p) or dest, exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)


def _run_download_loop(store, contract, dest_expr, tmp, order=None,
                       run="49359407597", att="1"):
    """Execute the workflow's foreach + `-n "$n" -D <expr>` + exit-1-on-error
    contract against the fake store. dest_expr is the literal -D argument
    template; "$n" inside it is the artifact name (pwsh interpolation);
    ${{ github.run_id }}/run_attempt in the artifact names bind the actual
    occurrence identity."""
    names = contract["names"] if order is None else order
    for n in names:
        concrete = (n.replace("${{ github.run_id }}", run)
                     .replace("${{ github.run_attempt }}", att))
        dest = os.path.join(tmp, *dest_expr.replace("$n", concrete)
                            .strip('"').split("/"))
        try:
            _fake_gh_download(store, concrete, dest)
        except _DownloadError:
            return False  # workflow: Write-Error + exit 1
    return True


def _env_record(interp_job, env_key, shard_index, run, att):
    """Real env-identity/v1 record produced by the maintained builder —
    byte-valid under validate_record."""
    return _genv.build_record(
        env_key=env_key, commit="a" * 40, tree="b" * 40, source="ci",
        ci_run_id=run, ci_attempt=att, ci_job=interp_job,
        shard_index=shard_index, shard_count=3, distributions=[])


class TestUnionDownloadLayout(unittest.TestCase):
    """REHP-3-B-R1 / F-2-716 — provider union artifact-download layout
    regression (T-01..T-20). Two distinct artifacts whose member filenames
    are identical across shards collided under the historical shared flat
    destination; the corrected contract extracts each artifact into its own
    shard-env/<artifact-name>/ directory — the exact layout the union's
    env-record loader and designated-reference path already require.
    Deterministic local fixtures only; no provider execution, no network."""

    RUN, ATT = "49359407597", "1"
    INTERP = {"312": ("backend-312", "ci-windows-py3.12"),
              "314": ("backend-314", "ci-windows-py3.14")}

    @classmethod
    def setUpClass(cls):
        cls.wf = open(WF, encoding="utf-8").read()
        cls.contracts = {
            "312": _wf_download_contract("backend-312-union"),
            "314": _wf_download_contract("backend-314-union")}

    def _store(self, interp):
        job, env_key = self.INTERP[interp]
        suf = "%s-%s" % (self.RUN, self.ATT)
        env_member = "env-backend-%s-%s.json" % (interp, suf)
        dep_member = "drift-backend-%s.json" % interp
        store = {}
        for sh in (0, 1, 2):
            rec = _env_record(job, env_key, sh, self.RUN, self.ATT)
            store["environment-identity-backend-%s-shard-%d-%s"
                  % (interp, sh, suf)] = {
                env_member: json.dumps(rec, sort_keys=True).encode("utf-8")}
            store["dep-enforcement-backend-%s-shard-%d-%s"
                  % (interp, sh, suf)] = {
                dep_member: json.dumps(
                    {"shard": sh, "verdict": "pass"}).encode("utf-8")}
        return store

    def _report(self):
        return {"violations": [], "observations": []}

    def _expect(self, interp):
        job, env_key = self.INTERP[interp]
        return {"commit": "a" * 40, "tree": "b" * 40, "run": self.RUN,
                "attempt": self.ATT, "env_key": env_key,
                "producer_job": job}

    # --- workflow contract shape -------------------------------------------
    def test_DL_contract_per_artifact_destination(self):
        # The committed -D expression must be the per-artifact directory
        # (corrected) — and NO flat `-D shard-env` (bare) may remain.
        for interp, key in (("312", "backend-312-union"),
                            ("314", "backend-314-union")):
            c = self.contracts[interp]
            self.assertEqual(c["dest_template"], '"shard-env/$n"',
                             "union %s must download each artifact into its "
                             "own shard-env/<artifact>/ dir" % key)
            self.assertNotRegex(
                c["step"], r'-D shard-env\s*$|-D "shard-env"',
                "flat shared -D shard-env must not remain in %s" % key)
            # exact ratified inventory: two env + two dep artifacts, literal
            self.assertEqual(
                c["names"],
                ["environment-identity-backend-%s-shard-0-"
                 "${{ github.run_id }}-${{ github.run_attempt }}" % interp,
                 "environment-identity-backend-%s-shard-1-"
                 "${{ github.run_id }}-${{ github.run_attempt }}" % interp,
                 "environment-identity-backend-%s-shard-2-"
                 "${{ github.run_id }}-${{ github.run_attempt }}" % interp,
                 "dep-enforcement-backend-%s-shard-0-"
                 "${{ github.run_id }}-${{ github.run_attempt }}" % interp,
                 "dep-enforcement-backend-%s-shard-1-"
                 "${{ github.run_id }}-${{ github.run_attempt }}" % interp,
                 "dep-enforcement-backend-%s-shard-2-"
                 "${{ github.run_id }}-${{ github.run_attempt }}" % interp])
        # error propagation preserved verbatim
        self.assertEqual(self.wf.count(
            'Write-Error "artifact download failed: $n"; exit 1'), 4)

    # --- T-01..T-20 ---------------------------------------------------------
    def test_DL_T01_historical_env_collision(self):
        # T-01: the PROVIDER-OBSERVED shape — identical env member filenames
        # across shards collide under flat shard-env extraction.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            c = self.contracts["312"]
            ok = _run_download_loop(store, c, "shard-env", tmp)
            self.assertFalse(ok, "flat -D shard-env must collide exactly as "
                                 "run 49359407597 did")
            # the first artifact's member was extracted before the collision
            env_root = os.path.join(tmp, "shard-env")
            self.assertTrue(os.path.isdir(env_root)
                            and any(f.startswith("env-")
                                    for f in os.listdir(env_root)))

    def test_DL_T02_corrected_env_extraction(self):
        # T-02: per-artifact dirs preserve BOTH identically-named members and
        # match the environment-identity-*/env-* consumer glob.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            c = self.contracts["312"]
            ok = _run_download_loop(store, c, c["dest_template"], tmp)
            self.assertTrue(ok)
            for sh in (0, 1, 2):
                d = os.path.join(
                    tmp, "shard-env",
                    "environment-identity-backend-312-shard-%d-%s-%s"
                    % (sh, self.RUN, self.ATT))
                self.assertTrue(os.path.isdir(d))
                self.assertIn("env-backend-312-%s-%s.json"
                              % (self.RUN, self.ATT), os.listdir(d))

    def test_DL_T03_historical_dep_collision(self):
        # T-03: dep-enforcement artifacts carry identically-named members
        # too — an equivalent (second) latent collision under flat layout.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            names = [n for n in self.contracts["312"]["names"]
                     if n.startswith("dep-enforcement")]
            ok = _run_download_loop(store, self.contracts["312"],
                                    "shard-env", tmp, order=names)
            self.assertFalse(ok)

    def test_DL_T04_corrected_dep_extraction(self):
        # T-04: dep artifacts land in sibling per-artifact dirs which the
        # env-record loader correctly ignores.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            c = self.contracts["312"]
            self.assertTrue(_run_download_loop(store, c,
                                               c["dest_template"], tmp))
            recs = _gpv._load_env_records(os.path.join(tmp, "shard-env"),
                                          self._report())
            self.assertEqual(len(recs), 3)
            self.assertTrue(all("environment-identity-" in p for p in recs))

    def test_DL_T05_T06_download_order(self):
        # T-05/T-06: ascending and descending shard orders both succeed
        # under the corrected contract (and both collided historically).
        for order in ((0, 1, 2), (2, 1, 0)):
            with tempfile.TemporaryDirectory() as tmp:
                store = self._store("314")
                c = self.contracts["314"]
                names = [n for s in order for n in c["names"]
                         if "shard-%d-" % s in n]
                self.assertTrue(_run_download_loop(store, c,
                                                   c["dest_template"], tmp,
                                                   order=names))
            with tempfile.TemporaryDirectory() as tmp2:
                store = self._store("314")
                self.assertFalse(_run_download_loop(store, self.contracts["314"],
                                                    "shard-env", tmp2,
                                                    order=names))

    def test_DL_T07_T08_union_command_contracts(self):
        # T-07/T-08: extracted 3.12 + 3.14 loops run end-to-end: four
        # artifact dirs under shard-env, all members present.
        for interp in ("312", "314"):
            with tempfile.TemporaryDirectory() as tmp:
                store = self._store(interp)
                c = self.contracts[interp]
                self.assertTrue(_run_download_loop(store, c,
                                                   c["dest_template"], tmp))
                dirs = sorted(os.listdir(os.path.join(tmp, "shard-env")))
                self.assertEqual(len(dirs), 6)
                concrete = sorted(
                    n.replace("${{ github.run_id }}", self.RUN)
                     .replace("${{ github.run_attempt }}", self.ATT)
                    for n in c["names"])
                self.assertEqual(dirs, concrete)

    def test_DL_T09_missing_artifact(self):
        # T-09: a missing expected artifact aborts the loop (exit-1 path).
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            missing = self.contracts["312"]["names"][1]\
                .replace("${{ github.run_id }}", self.RUN)\
                .replace("${{ github.run_attempt }}", self.ATT)
            del store[missing]
            self.assertFalse(_run_download_loop(
                store, self.contracts["312"],
                self.contracts["312"]["dest_template"], tmp))

    def test_DL_T10_no_unexpected_selection(self):
        # T-10: selection is a literal expected inventory — no wildcard or
        # open-ended retrieval; an unexpected artifact is never fetched.
        for interp in ("312", "314"):
            self.assertEqual(len(self.contracts[interp]["names"]), 6)
            self.assertNotIn("*", "".join(self.contracts[interp]["names"]))
            self.assertNotIn("union-verification",
                             "".join(self.contracts[interp]["names"]))
        self.assertNotIn("run download", re.search(
            r"\n  governance-accept:\n.*", self.wf, re.DOTALL).group(0))

    def test_DL_T11_extraction_failure_stops(self):
        # T-11: a mid-loop failure stops the loop — subsequent artifacts are
        # never fetched (fail-fast within the step).
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            c = self.contracts["312"]
            gone = c["names"][-1]\
                .replace("${{ github.run_id }}", self.RUN)\
                .replace("${{ github.run_attempt }}", self.ATT)
            del store[gone]
            fetched = []
            for n in c["names"]:
                concrete = (n.replace("${{ github.run_id }}", self.RUN)
                             .replace("${{ github.run_attempt }}", self.ATT))
                dest = os.path.join(tmp, *c["dest_template"]
                                    .replace("$n", concrete)
                                    .strip('"').split("/"))
                try:
                    _fake_gh_download(store, concrete, dest)
                    fetched.append(n)
                except _DownloadError:
                    break
            self.assertEqual(fetched, c["names"][:5])

    def test_DL_T12_partial_extraction_rejected(self):
        # T-12: only shard-0's env record present -> the REAL verifier fails
        # MISSING_ENV_RECORD; no acceptance can be established.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            c = self.contracts["312"]
            _run_download_loop(store, c, c["dest_template"], tmp,
                               order=c["names"][:1])
            report = self._report()
            by_index = _gpv._verify_env_records(
                os.path.join(tmp, "shard-env"), 3, self._expect("312"), report)
            self.assertEqual(sorted(by_index), [0])
            self.assertTrue(any(v["code"] == "MISSING_ENV_RECORD"
                                for v in report["violations"]))

    def test_DL_T13_stale_and_malformed_rejected(self):
        # T-13: stale flat members in shard-env are ignored by the consumer
        # glob; a malformed record under an env dir fails validation.
        with tempfile.TemporaryDirectory() as tmp:
            env_dir = os.path.join(tmp, "shard-env")
            os.makedirs(env_dir)
            open(os.path.join(env_dir, "env-stale-leftover.json"),
                 "w").write("{}")
            recs = _gpv._load_env_records(env_dir, self._report())
            self.assertEqual(recs, {})
            bad_dir = os.path.join(
                env_dir, "environment-identity-backend-312-shard-0-x-1")
            os.makedirs(bad_dir)
            open(os.path.join(bad_dir, "env-backend-312-x-1.json"),
                 "w").write('{"schema": "bogus"}')
            report = self._report()
            _gpv._load_env_records(env_dir, report)
            self.assertTrue(any(v["code"] == "MALFORMED_EVIDENCE"
                                for v in report["violations"]))

    def test_DL_T14_member_bytes_preserved(self):
        # T-14: extracted member bytes are identical to the produced bytes.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            c = self.contracts["312"]
            _run_download_loop(store, c, c["dest_template"], tmp)
            for n in store:
                d = os.path.join(tmp, "shard-env", n)
                for member, data in store[n].items():
                    got = open(os.path.join(d, member), "rb").read()
                    self.assertEqual(hashlib.sha256(got).hexdigest(),
                                     hashlib.sha256(data).hexdigest())

    def test_DL_T15_content_shard_identity(self):
        # T-15: shard identity derives from RECORD CONTENT (binding.shard),
        # not directory or member names — two records claiming the same
        # index are a DUPLICATE_ENV_RECORD violation even in distinct dirs.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            job, env_key = self.INTERP["312"]
            suf = "%s-%s" % (self.RUN, self.ATT)
            # corrupt shard-1's record to claim index 0
            store["environment-identity-backend-312-shard-1-%s" % suf] = {
                "env-backend-312-%s.json" % suf: json.dumps(
                    _env_record(job, env_key, 0, self.RUN, self.ATT),
                    sort_keys=True).encode("utf-8")}
            c = self.contracts["312"]
            _run_download_loop(store, c, c["dest_template"], tmp)
            report = self._report()
            _gpv._verify_env_records(os.path.join(tmp, "shard-env"), 3,
                                     self._expect("312"), report)
            self.assertTrue(any(v["code"] == "DUPLICATE_ENV_RECORD"
                                for v in report["violations"]))

    def test_DL_T16_designated_transfer_after_union(self):
        # T-16: corrected layout + real consumer verification -> the exact
        # refpub path for designated shard-0 exists and validates.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            c = self.contracts["312"]
            _run_download_loop(store, c, c["dest_template"], tmp)
            env_dir = os.path.join(tmp, "shard-env")
            report = self._report()
            by_index = _gpv._verify_env_records(
                env_dir, 3, self._expect("312"), report)
            self.assertEqual(sorted(by_index), [0, 1, 2])
            self.assertEqual(report["violations"], [])
            ref = os.path.join(
                env_dir,
                "environment-identity-backend-312-shard-0-%s-%s"
                % (self.RUN, self.ATT),
                "env-backend-312-%s-%s.json" % (self.RUN, self.ATT))
            self.assertTrue(os.path.isfile(ref))
            rec = _genv.validate_record(json.load(open(ref)))
            self.assertEqual(rec["binding"]["shard"]["index"], 0)

    def test_DL_T17_no_transfer_after_failure(self):
        # T-17: when the loop fails (historical shape), the designated ref
        # path is absent — no reference can be materialized.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            ok = _run_download_loop(store, self.contracts["312"],
                                    "shard-env", tmp)
            self.assertFalse(ok)
            ref = os.path.join(
                tmp, "shard-env",
                "environment-identity-backend-312-shard-0-%s-%s"
                % (self.RUN, self.ATT),
                "env-backend-312-%s-%s.json" % (self.RUN, self.ATT))
            self.assertFalse(os.path.exists(ref))

    def test_DL_T17b_third_shard_env_missing_rejected(self):
        # N=3: shard-2's env artifact absent -> MISSING_ENV_RECORD, index
        # set incomplete; no acceptance can be established.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            suf = "%s-%s" % (self.RUN, self.ATT)
            missing = "environment-identity-backend-312-shard-2-%s" % suf
            assert missing in store
            names = [n for n in self.contracts["312"]["names"]
                     if not n.startswith("dep-enforcement")]
            # download only shard-0/1 env artifacts (skip shard-2)
            names = [n for n in names if "-shard-2-" not in n]
            _run_download_loop(store, self.contracts["312"],
                               self.contracts["312"]["dest_template"], tmp,
                               order=names)
            report = self._report()
            by_index = _gpv._verify_env_records(
                os.path.join(tmp, "shard-env"), 3,
                self._expect("312"), report)
            self.assertEqual(sorted(by_index), [0, 1])
            self.assertTrue(any(v["code"] == "MISSING_ENV_RECORD"
                                for v in report["violations"]))

    def test_DL_T17c_third_shard_dep_download_failure_aborts(self):
        # N=3: the shard-2 dep-enforcement artifact fails mid-loop -> the
        # loop aborts with exit-1 semantics; the designated ref is absent.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            suf = "%s-%s" % (self.RUN, self.ATT)
            gone = "dep-enforcement-backend-312-shard-2-%s" % suf
            assert gone in store
            del store[gone]
            self.assertFalse(_run_download_loop(
                store, self.contracts["312"],
                self.contracts["312"]["dest_template"], tmp))

    def test_DL_T17d_shard2_env_substitution_rejected(self):
        # N=3: a shard-2 identity record substituted into the shard-0 dir
        # cannot satisfy the designated shard-0 slot -> designated ref
        # publication is impossible and DUPLICATE_ENV_RECORD fires.
        with tempfile.TemporaryDirectory() as tmp:
            store = self._store("312")
            job, env_key = self.INTERP["312"]
            suf = "%s-%s" % (self.RUN, self.ATT)
            store["environment-identity-backend-312-shard-0-%s" % suf] = {
                "env-backend-312-%s.json" % suf: json.dumps(
                    _env_record(job, env_key, 2, self.RUN, self.ATT),
                    sort_keys=True).encode("utf-8")}
            c = self.contracts["312"]
            _run_download_loop(store, c, c["dest_template"], tmp)
            report = self._report()
            by_index = _gpv._verify_env_records(
                os.path.join(tmp, "shard-env"), 3,
                self._expect("312"), report)
            self.assertNotIn(0, by_index)
            self.assertTrue(any(v["code"] == "DUPLICATE_ENV_RECORD"
                                for v in report["violations"]))

    def test_DL_T18_downstream_gates_preserved(self):
        # T-18: producer-gate and union-enforcement steps unchanged.
        self.assertIn("Reference producer outcome (enforce)", self.wf)
        self.assertIn('if ($u -ne "success")', self.wf)
        self.assertIn("Union results (enforce)", self.wf)
        self.assertIn("Verify partition evidence (enforce)", self.wf)
        self.assertIn("Publish designated reference (union transfer, "
                      "enforce)", self.wf)

    def test_DL_T19_no_overwrite_masking(self):
        # T-19: neither layout masks members by overwrite — the fake gh
        # refuses to overwrite exactly as the real gh did at provider.
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.join(tmp, "flat")
            os.makedirs(d)
            open(os.path.join(d, "env-backend-312-x-1.json"), "w").write("1")
            with self.assertRaises(_DownloadError):
                _fake_gh_download(
                    {"a": {"env-backend-312-x-1.json": b"2"}}, "a", d)

    def test_DL_T20_evidence_layout_unchanged(self):
        # T-20: the evidence family keeps flat -D shard-evidence — its member
        # filenames are shard-qualified, so no collision is possible; the
        # recursive **/*.jsonl consumer glob accepts the layout.
        for interp in ("312", "314"):
            c = self.contracts[interp]
            self.assertIn("-D shard-evidence", c["step"])
            ev = re.findall(
                r'"(governance-evidence-backend-%s-shard-\d'
                r'-\$\{\{ github\.run_id \}\}-\$\{\{ github\.run_attempt \}\})"'
                % interp, c["step"])
            self.assertEqual(len(ev), 3)
        members = ["evidence-backend-312-shard-%d.jsonl" % s for s in (0, 1, 2)]
        self.assertEqual(len(set(members)), 3)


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
