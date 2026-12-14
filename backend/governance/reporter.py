"""Development-only canonical pytest evidence reporter.

Opt-in activation only: the plugin is inert unless loaded explicitly
(``-p governance.reporter``) AND given an output path
(``--governance-evidence=PATH``). The path is opened create-only; an
existing file is a hard error so evidence can never silently overwrite.

Records are bounded JSONL (one JSON object per line, allowlisted fields).
Environment identities are *asserted* (env vars / git), not independently
verified — verification cross-checks them in ``governance.verify``.

This is an observational reporter, not a tamper boundary: test code in the
same process could fabricate records. No such claim is made.

Record order: header -> collection -> case (per phase) -> deselected ->
session. A missing session record means incomplete/interrupted evidence.
"""

from __future__ import annotations

import json
import os
import subprocess

from . import evidence_schema as S
from . import partition as _partition

_OPTION = "--governance-evidence"


def pytest_addoption(parser):
    parser.addoption(
        _OPTION,
        metavar="PATH",
        default=None,
        help="Write canonical governance evidence (JSONL, create-only) to PATH. "
        "Development-only; inactive unless set.",
    )


def pytest_configure(config):
    path = config.getoption(_OPTION, None)
    if path is None:
        return
    config.pluginmanager.register(_Reporter(config, path), "governance-reporter")


def _git(rootpath, *args):
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(rootpath),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


class _Reporter:
    def __init__(self, config, path):
        self._config = config
        self._path = os.fspath(path) if not isinstance(path, str) else path
        self._fh = None
        self._deselected = []
        self._collection_seen = False

    # -- helpers ---------------------------------------------------------
    def _emit(self, record):
        self._fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._fh.flush()

    def _fail(self, msg):
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        raise RuntimeError(f"governance reporter: {msg}")

    # -- hooks ------------------------------------------------------------
    def pytest_sessionstart(self, session):
        # Create-only: refuse to overwrite existing evidence.
        parent = os.path.dirname(os.path.abspath(self._path))
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError as exc:
            self._fail(f"cannot create evidence dir {parent}: {exc}")
        try:
            self._fh = open(self._path, "x", encoding="utf-8", newline="\n")  # noqa: SIM115 — long-lived session handle
        except FileExistsError:
            self._fail(f"evidence path already exists: {self._path}")
        except OSError as exc:
            self._fail(f"cannot open evidence path {self._path}: {exc}")

        rootpath = session.config.rootpath
        commit = _git(rootpath, "rev-parse", "HEAD")
        tree = _git(rootpath, "rev-parse", "HEAD^{tree}")
        in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
        interp = S.interpreter_identity()
        self._emit(
            {
                "schema": S.EVIDENCE_SCHEMA,
                "type": "header",
                "asserted": {
                    "commit": commit,
                    "tree": tree,
                    "env_key": S.current_env_key(),
                    "source": "ci" if in_ci else "local",
                    "ci_run_id": os.environ.get("GITHUB_RUN_ID"),
                    "ci_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
                    # CIPR: shard executions assert their distinct shard
                    # identity via GOVERNANCE_CI_JOB; unsharded and legacy
                    # runs keep the plain GITHUB_JOB value.
                    "ci_job": os.environ.get("GOVERNANCE_CI_JOB")
                    or os.environ.get("GITHUB_JOB"),
                    "ci_sha": os.environ.get("GITHUB_SHA"),
                },
                "interpreter": interp,
                "rootdir": rootpath.name,
                "nodeid_prefix": "tests",
            }
        )

    def pytest_collection_finish(self, session):
        self._collection_seen = True
        nodeids = [item.nodeid for item in session.items]
        rec = {
            "schema": S.EVIDENCE_SCHEMA,
            "type": "collection",
            "status": "complete",
            "count": len(nodeids),
            "nodeids": nodeids,
        }
        # CIPR: when governance.partition filtered the collection, emit the
        # observed canonical collection and the exact partition binding as
        # additive fields. The executed subset must equal the recorded
        # assignment exactly — a mismatch is a hard error, never silent.
        part = _partition.active_partition(session.config)
        self._shard_active = part is not None
        if part is not None:
            if sorted(nodeids) != sorted(part["assigned_nodeids"]):
                self._fail("executed subset != recorded partition assignment")
            rec["canonical_count"] = len(part["canonical_nodeids"])
            rec["canonical_nodeids"] = part["canonical_nodeids"]
            rec["partition"] = part["partition"]
        self._emit(rec)

    def pytest_deselected(self, items):
        for item in items:
            self._deselected.append(item.nodeid)

    def pytest_runtest_logreport(self, report):
        rec = {
            "schema": S.EVIDENCE_SCHEMA,
            "type": "case",
            "nodeid": report.nodeid,
            "when": report.when,
            "outcome": report.outcome,
        }
        # CIPR: bounded per-phase duration telemetry on shard executions
        # (descriptive only — never a PASS/FAIL input; unsharded evidence
        # stays byte-identical). Missing timing is omitted, never zero.
        if getattr(self, "_shard_active", False):
            dur = getattr(report, "duration", None)
            if isinstance(dur, (int, float)) and not isinstance(dur, bool) and dur == dur and dur >= 0:
                rec["duration_s"] = float(dur)
        wasxfail = getattr(report, "wasxfail", None)
        strict_xpass = (
            report.outcome == "failed"
            and isinstance(report.longrepr, str)
            and "XPASS(strict)" in report.longrepr
        )
        if wasxfail is not None or strict_xpass:
            rec["wasxfail"] = True
        if report.outcome == "skipped" or wasxfail is not None or strict_xpass:
            rec["reason"] = self._extract_reason_class(report)
        self._emit(rec)

    @staticmethod
    def _extract_reason_class(report):
        # F2: the evidence "reason" field carries a closed reason
        # CLASSIFICATION, never raw reason text. The observed longrepr text
        # is normalized then matched by exact equality against the reviewed
        # reason texts; anything else yields the fixed "unclassified" value.
        # No fragment of the original text is emitted — arbitrary payloads
        # (sentinels, secrets) cannot enter canonical evidence through the
        # reason channel. No tracebacks, no exception reprs, no captured
        # output (N5).
        lr = report.longrepr
        try:
            if isinstance(lr, tuple) and len(lr) >= 3 and isinstance(lr[2], str):
                return S.classify_reason(lr[2])
            if isinstance(lr, str) and "XPASS(strict)" in lr:
                return S.classify_reason(lr)
            text = getattr(lr, "reprcrash", None)
            if text is not None and isinstance(getattr(text, "message", None), str):
                return S.classify_reason(text.message)
        except (AttributeError, TypeError, IndexError):
            pass
        return S.UNCLASSIFIED_REASON

    def pytest_sessionfinish(self, session, exitstatus):
        if self._fh is None:
            return
        if self._deselected:
            self._emit(
                {
                    "schema": S.EVIDENCE_SCHEMA,
                    "type": "deselected",
                    "count": len(self._deselected),
                    "nodeids": self._deselected,
                }
            )
        if not self._collection_seen:
            self._emit(
                {
                    "schema": S.EVIDENCE_SCHEMA,
                    "type": "collection",
                    "status": "incomplete",
                    "count": 0,
                    "nodeids": [],
                }
            )
        self._emit(
            {
                "schema": S.EVIDENCE_SCHEMA,
                "type": "session",
                "status": "complete",
                "exitstatus": int(exitstatus),
            }
        )
        self._fh.close()
        self._fh = None

    def pytest_unconfigure(self, config):
        if self._fh is not None:
            # Session ended without sessionfinish (hard interrupt): evidence
            # is honestly incomplete — no session record is emitted.
            self._fh.close()
            self._fh = None
