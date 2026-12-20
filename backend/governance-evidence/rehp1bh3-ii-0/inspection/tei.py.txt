"""Temporal Evidence Integrity evaluator (tei-input/v1, tei-result/v1).

Pure deterministic temporal evaluation over supplied representation-layer
records (REHP-1C-II): explicit timestamp provenance (TEI-R1), closed event
kinds (TEI-R2), monotonic clock domains (TEI-R3/R4), declared causal
ordering (TEI-R5), forward/backdated label detection (TEI-R6), bounded
uncertainty intervals (TEI-R7), cross-attempt chronology (TEI-R8),
promotion/completion prerequisite ordering (TEI-R9), no fabricated
precision (TEI-R10), recovery chronology (TEI-R13), authorization and
invocation association (TEI-R14), mandatory-stop chronology (TEI-R15),
precision and uncertainty preservation (TEI-R16), bounded causal-graph
consistency (TEI-R17) and historical limitation non-escalation (TEI-R18).
TEI-R11/R12 remain registered requirement identities whose evaluative
substance is carried by TEI-R13..R18.

No filesystem observation, no subprocess, no network, no wall-clock
acquisition, no environment discovery, no publication orchestration and no
owner-acceptance authority — the result's owner_acceptance dimension is
always NOT_EVALUATED. Depends only on evidence_schema and uem
representation primitives. Development-only governance infrastructure.
"""

from __future__ import annotations

import datetime as _dt
import math
import re

from . import evidence_schema as S
from . import uem

INPUT_SCHEMA = "tei-input/v1"
EVENT_SCHEMA = "tei-event/v1"
EDGE_SCHEMA = "tei-causal-edge/v1"
RESULT_SCHEMA = "tei-result/v1"

# Evaluator ceilings: events/edges/metadata/string/findings reuse the
# accepted UEM/A14 ceilings; evaluator-specific ceilings are explicit and
# no weaker than the architecture constraints (DEC-REHP-164).
BOUNDS = {
    "input_bytes": 262144,
    "events": uem.CEILINGS["temporal_event_refs"],
    "event_id_chars": 128,
    "timestamp_chars": 64,
    "clock_domains": 64,
    "uncertainty_records": 8192,
    "causal_edges": uem.CEILINGS["association_count"],
    "traversal_work": 65536,
    "elevation_claims": 256,
    "metadata_depth": uem.CEILINGS["metadata_depth"],
    "metadata_nodes": uem.CEILINGS["metadata_nodes"],
    "string_bytes": uem.CEILINGS["string_bytes"],
    "findings": 2048,
    "result_bytes": 262144,
}

# The nine accepted canonical event kinds (authorization §19) plus the
# scenario roles named by TEI-R14/R15 (authorization §14/§15).
CANONICAL_KINDS = frozenset(
    {
        "occurrence",
        "observation",
        "evidence_authoring",
        "evidence_finalization",
        "publication",
        "verification",
        "owner_ratification",
        "checkpoint_promotion",
        "technical_completion",
    }
)
SCENARIO_ROLE_KINDS = frozenset(
    {
        "authorization",
        "reservation",
        "invocation",
        "execution_start",
        "execution_end",
        "stop_trigger",
        "stop",
        "recovery_authorization",
    }
)
EVENT_KINDS = CANONICAL_KINDS | SCENARIO_ROLE_KINDS

PROVENANCE = frozenset(
    {
        "machine_observed",
        "asserted",
        "recorded",
        "authoring_label",
        "unknown",
    }
)
PRECISION = frozenset(
    {
        "day",
        "second",
        "millisecond",
        "microsecond",
        "nanosecond",
        "epoch_second",
        "float_second",
        "label_text",
        "none",
    }
)
# Precision -> required fractional-second digit count for wall-clock text.
_FRAC_DIGITS = {"second": 0, "millisecond": 3, "microsecond": 6, "nanosecond": 9}

CONTEXT_DISPOSITIONS = frozenset(
    {
        "EXECUTED_SUCCESS",
        "EXECUTED_FAILURE",
        "CANCELLED",
        "PATH_SKIPPED",
        "INHERITED_FROM_ATTEMPT",
        "MISSING_RESULT",
        "UNKNOWN_RESULT",
    }
)

LIMITATION_CLASSES = frozenset(
    {
        "unknown_exit",
        "asserted_timestamp",
        "authoring_label",
        "recorded_identity_only",
        "partial_evidence",
        "later_publication",
        "ratification",
    }
)
ELEVATION_CLAIMS = frozenset(
    {
        "observed_exit",
        "machine_observed_timestamp",
        "event_observation",
        "byte_verification",
        "complete_evidence",
        "contemporaneous_publication",
        "execution_compliance",
    }
)
# TEI-R18: claims each limitation class can never support.
_FORBIDDEN_ELEVATIONS = {
    "unknown_exit": frozenset({"observed_exit", "execution_compliance"}),
    "asserted_timestamp": frozenset(
        {"machine_observed_timestamp", "contemporaneous_publication"}
    ),
    "authoring_label": frozenset(
        {"event_observation", "contemporaneous_publication"}
    ),
    "recorded_identity_only": frozenset(
        {"byte_verification", "complete_evidence"}
    ),
    "partial_evidence": frozenset({"complete_evidence", "byte_verification"}),
    "later_publication": frozenset({"contemporaneous_publication"}),
    "ratification": frozenset(
        {"execution_compliance", "contemporaneous_publication"}
    ),
}

EDGE_TYPES = frozenset(
    {
        "requires_before",
        "prerequisite_of",
        "authorization_of",
        "reservation_of",
        "invocation_of",
        "recovery_of",
        "ratifies",
        "attempt_successor",
        "inherited_from",
        "label_of",
        "stop_trigger_of",
    }
)
# Edges where the `from` event is required to precede the `to` event.
_FORWARD_ORDER = frozenset(
    {
        "requires_before",
        "prerequisite_of",
        "authorization_of",
        "reservation_of",
        "invocation_of",
        "stop_trigger_of",
    }
)
# Edges where the `to` event is required to precede the `from` event.
_REVERSE_ORDER = frozenset(
    {"ratifies", "attempt_successor", "inherited_from", "recovery_of"}
)
_ORDER_EDGES = _FORWARD_ORDER | _REVERSE_ORDER

FINDING_CODES = frozenset(
    {
        "CAUSAL_VIOLATION",
        "UNCERTAIN_SKEW",
        "NONCOMPARABLE_CLOCK",
        "LABEL_INCONSISTENCY",
        "MISSING_TEMPORAL_EVIDENCE",
        "NEGATIVE_ELAPSED",
        "INVALID_REFERENCE",
        "SELF_DEPENDENCY",
        "CYCLE",
        "ATTEMPT_ASSOCIATION_ERROR",
        "MISREPRESENTED_INHERITANCE",
        "UNSUPPORTED_ORDERING",
        "UNSUPPORTED_CLAIM",
        "LIMITATION_ESCALATION",
        "LIMIT_EXCEEDED",
        "MISLABELED_KIND",
        "DELAYED_STOP",
    }
)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_CLOCK_DOMAIN_RE = re.compile(
    r"^(utc_wall|monotonic):[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$"
)
_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})"
    r"(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})$"
)
_DAY_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_INT64_MAX = 9223372036854775807
_EPOCH = _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc)
_NS = 1000000000


class TEIRejected(ValueError):
    """Structural refusal: malformed, unsupported or oversized input.
    Fail-closed — no partial acceptance (UEMRejected precedent)."""


class _LimitHit(Exception):
    def __init__(self, bound: str):
        super().__init__(bound)
        self.bound = bound


def _rej(msg: str) -> None:
    raise TEIRejected(msg)


def _is_str(v) -> bool:
    return isinstance(v, str)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v) -> bool:
    return _is_int(v) or (isinstance(v, float) and not isinstance(v, bool))


def _echo(v, limit: int = 128) -> str:
    try:
        text = repr(v)
    except Exception:  # pragma: no cover - defensive
        return "<unrepresentable>"
    if len(text) > limit:
        text = text[:limit] + "...<truncated>"
    return text


def _check_text(v, name: str) -> str:
    if not _is_str(v):
        _rej(f"{name}: must be a string")
    try:
        b = v.encode("utf-8")
    except UnicodeEncodeError:
        _rej(f"{name}: invalid Unicode")
    if len(b) > BOUNDS["string_bytes"]:
        _rej(f"{name}: exceeds string bound")
    return v


def _check_id(v, name: str) -> str:
    _check_text(v, name)
    if len(v.encode("utf-8")) > BOUNDS["event_id_chars"] or not _ID_RE.match(v):
        _rej(f"{name}: invalid identity")
    return v


def _check_int(v, name: str, lo: int = 0, hi: int = _INT64_MAX) -> int:
    if not _is_int(v):
        _rej(f"{name}: integer required (bool/float/str refused)")
    if v < lo or v > hi:
        _rej(f"{name}: out of bounds")
    return v


def _check_number_nodes(v, depth: int, budget: list) -> None:
    if depth > BOUNDS["metadata_depth"]:
        _rej("metadata: depth bound exceeded")
    budget[0] += 1
    if budget[0] > BOUNDS["metadata_nodes"]:
        _rej("metadata: aggregate node budget exceeded")
    if isinstance(v, dict):
        for k, x in v.items():
            _check_text(k, "metadata key")
            _check_number_nodes(x, depth + 1, budget)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _check_number_nodes(x, depth + 1, budget)
    elif isinstance(v, bool) or v is None or _is_str(v):
        return
    elif isinstance(v, int):
        _check_int(v, "metadata integer", -_INT64_MAX)
    elif isinstance(v, float):
        if not math.isfinite(v):
            _rej("metadata: non-finite number")
    else:
        _rej("metadata: unsupported node type")


def canonical_bytes(obj) -> bytes:
    return S.canonical_json_bytes(obj)


def result_digest(result: dict) -> str:
    """SHA-256 over the canonical result with the digest field excluded —
    same self-exclusion pattern as UEM-R4."""
    payload = {k: v for k, v in result.items() if k != "result_digest"}
    return S.sha256_bytes(S.canonical_json_bytes(payload))


def _wall_ns(match) -> int:
    """Nanoseconds since epoch from a validated _TS_RE match."""
    try:
        dt = _dt.datetime(
            int(match[1]), int(match[2]), int(match[3]),
            int(match[4]), int(match[5]), int(match[6]),
        )
    except ValueError:
        _rej("time.value: invalid calendar or clock value")
    off = match[8]
    if off == "Z":
        tz = _dt.timezone.utc
    else:
        sign = 1 if off[0] == "+" else -1
        oh, om = int(off[1:3]), int(off[4:6])
        if oh > 23 or om > 59:
            _rej("time.value: invalid offset")
        tz = _dt.timezone(sign * _dt.timedelta(hours=oh, minutes=om))
    dt = dt.replace(tzinfo=tz).astimezone(_dt.timezone.utc)
    ns = int((dt - _EPOCH).total_seconds()) * _NS
    frac = match[7] or ""
    if frac:
        ns += int(frac.ljust(9, "0"))
    return ns


def _day_ns(match) -> int:
    try:
        d = _dt.datetime(
            int(match[1]), int(match[2]), int(match[3]),
            tzinfo=_dt.timezone.utc,
        )
    except ValueError:
        _rej("time.value: invalid calendar date")
    return int((d - _EPOCH).total_seconds()) * _NS


def _parse_wall(text: str, precision: str) -> int:
    """Parse a wall-clock timestamp. Declared precision must match the
    supplied digits exactly — no fabricated precision (TEI-R10)."""
    m = _TS_RE.match(text)
    if m:
        if precision == "day":
            _rej("time.value: day precision requires YYYY-MM-DD form")
        frac = m[7] or ""
        if len(frac) != _FRAC_DIGITS[precision]:
            _rej(
                f"time.value: declared precision {precision} mismatches "
                "supplied digits (fabricated/unsupported precision)"
            )
        return _wall_ns(m)
    dm = _DAY_RE.match(text)
    if dm and precision == "day":
        return _day_ns(dm)
    _rej("time.value: malformed or non-UTC timestamp")


def _parse_label_ns(text: str):
    """Best-effort parse of declared-label text into epoch ns. Returns
    int ns or None when the text is not a recognizable timestamp — labels
    are never normalized into clock values (TEI-R6/R16)."""
    m = _TS_RE.match(text)
    if m:
        try:
            return _wall_ns(m)
        except TEIRejected:
            return None
    dm = _DAY_RE.match(text)
    if dm:
        try:
            return _day_ns(dm)
        except TEIRejected:
            return None
    if re.match(r"^-?\d{1,19}$", text):
        return int(text) * _NS
    return None


def _check_time(t) -> dict:
    """Validate a temporal value (TEI-R1): every value carries explicit
    domain, provenance, precision and optional uncertainty. A bare
    timestamp is malformed; a missing value is explicit, never invented."""
    if not isinstance(t, dict):
        _rej("time: must be an object")
    allowed = {"value", "domain", "provenance", "precision",
               "uncertainty_seconds", "missing_reason"}
    unknown = set(t) - allowed
    if unknown:
        _rej(f"time: prohibited fields {sorted(unknown)}")
    for f in ("domain", "provenance", "precision", "value"):
        if f not in t:
            _rej(f"time: missing required field {f}")
    dom = _check_text(t["domain"], "time.domain")
    prov = t["provenance"]
    if prov not in PROVENANCE:
        _rej(f"time.provenance: unsupported {_echo(prov)}")
    prec = t["precision"]
    if prec not in PRECISION:
        _rej(f"time.precision: unsupported {_echo(prec)}")
    unc = t.get("uncertainty_seconds")
    if unc is not None:
        if not _is_num(unc) or unc < 0:
            _rej("time.uncertainty_seconds: non-negative number required")
    out = {"domain": dom, "provenance": prov, "precision": prec,
           "uncertainty": unc, "interval": None, "label": None}

    if dom == "missing":
        if t["value"] is not None:
            _rej("time.value: missing domain requires null value")
        if prec != "none":
            _rej("time.precision: missing domain requires precision none")
        mr = t.get("missing_reason")
        if not _is_str(mr) or not mr:
            _rej("time.missing_reason: required for missing domain")
        _check_text(mr, "time.missing_reason")
        return out

    if t["value"] is None:
        _rej("time.value: null permitted only on missing domain")

    if dom == "declared_label":
        if prec != "label_text":
            _rej("time.precision: declared_label requires label_text")
        if prov != "authoring_label":
            _rej("time.provenance: declared_label requires authoring_label")
        out["label"] = _check_text(t["value"], "time.value")
        return out

    if not _CLOCK_DOMAIN_RE.match(dom) and dom != "git_epoch":
        _rej(f"time.domain: unsupported {_echo(dom)}")

    if dom == "git_epoch":
        if prec != "epoch_second":
            _rej("time.precision: git_epoch requires epoch_second")
        v = _check_int(t["value"], "time.value", -_INT64_MAX, _INT64_MAX)
        lo = hi = v * _NS
    elif dom.startswith("utc_wall:"):
        _check_text(t["value"], "time.value")
        if len(t["value"].encode("utf-8")) > BOUNDS["timestamp_chars"]:
            _rej("time.value: exceeds timestamp bound")
        if prec != "day" and prec not in _FRAC_DIGITS:
            _rej(f"time.precision: unsupported for wall clock {_echo(prec)}")
        lo = hi = _parse_wall(t["value"], prec)
    else:  # monotonic:<id>
        if prec != "float_second":
            _rej("time.precision: monotonic requires float_second")
        if not _is_num(t["value"]):
            _rej("time.value: monotonic requires a number")
        lo = hi = float(t["value"])

    if unc is not None:
        u = float(unc)
        if dom.startswith("monotonic:"):
            lo, hi = lo - u, hi + u
        else:
            uns = int(round(u * _NS))
            lo, hi = lo - uns, hi + uns
    out["interval"] = (lo, hi)
    return out


def _check_ci(ci) -> dict:
    if not isinstance(ci, dict) or not set(ci) <= {"run", "attempt", "job"} \
            or not ci:
        _rej("ci: bad fields")
    out = {}
    if "run" in ci:
        out["run"] = _check_int(ci["run"], "ci.run", 1)
    if "attempt" in ci:
        out["attempt"] = _check_int(ci["attempt"], "ci.attempt", 1)
    if "job" in ci:
        out["job"] = _check_text(ci["job"], "ci.job")
    return out


def validate_event(obj) -> dict:
    if not isinstance(obj, dict):
        _rej("event: not an object")
    allowed = {"schema", "event_id", "kind", "time", "ci", "disposition",
               "limitation", "supplies_missing_exit", "replaces"}
    unknown = set(obj) - allowed
    if unknown:
        _rej(f"event: prohibited fields {sorted(unknown)}")
    for f in ("schema", "event_id", "kind", "time"):
        if f not in obj:
            _rej(f"event: missing required field {f}")
    if obj["schema"] != EVENT_SCHEMA:
        _rej(f"event.schema: unsupported {_echo(obj['schema'])}")
    kind = obj["kind"]
    if kind not in EVENT_KINDS:
        _rej(f"event.kind: unsupported {_echo(kind)}")
    out = {
        "schema": EVENT_SCHEMA,
        "event_id": _check_id(obj["event_id"], "event.event_id"),
        "kind": kind,
        "time": _check_time(obj["time"]),
    }
    if "ci" in obj:
        out["ci"] = _check_ci(obj["ci"])
    if "disposition" in obj:
        if obj["disposition"] not in CONTEXT_DISPOSITIONS:
            _rej(f"event.disposition: unsupported {_echo(obj['disposition'])}")
        out["disposition"] = obj["disposition"]
    if "limitation" in obj:
        if obj["limitation"] not in LIMITATION_CLASSES:
            _rej(f"event.limitation: unsupported {_echo(obj['limitation'])}")
        out["limitation"] = obj["limitation"]
    if obj.get("supplies_missing_exit") is not None:
        if not isinstance(obj["supplies_missing_exit"], bool):
            _rej("event.supplies_missing_exit: boolean required")
        out["supplies_missing_exit"] = obj["supplies_missing_exit"]
    if "replaces" in obj:
        if obj["replaces"] is not None:
            out["replaces"] = _check_id(obj["replaces"], "event.replaces")
    return out


def _check_edge(obj) -> dict:
    if not isinstance(obj, dict):
        _rej("causal_edge: not an object")
    allowed = {"schema", "type", "from", "to", "note"}
    unknown = set(obj) - allowed
    if unknown:
        _rej(f"causal_edge: prohibited fields {sorted(unknown)}")
    for f in ("schema", "type", "from", "to"):
        if f not in obj:
            _rej(f"causal_edge: missing required field {f}")
    if obj["schema"] != EDGE_SCHEMA:
        _rej(f"causal_edge.schema: unsupported {_echo(obj['schema'])}")
    et = obj["type"]
    if et not in EDGE_TYPES:
        _rej(f"causal_edge.type: unsupported {_echo(et)}")
    out = {"schema": EDGE_SCHEMA, "type": et,
           "from": _check_id(obj["from"], "causal_edge.from"),
           "to": _check_id(obj["to"], "causal_edge.to")}
    if "note" in obj:
        out["note"] = _check_text(obj["note"], "causal_edge.note")
    return out


def _check_elevation(obj) -> dict:
    if not isinstance(obj, dict) or set(obj) != {"event", "claim"}:
        _rej("elevation_claim: bad fields")
    claim = obj["claim"]
    if claim not in ELEVATION_CLAIMS:
        _rej(f"elevation_claim.claim: unsupported {_echo(claim)}")
    return {"event": _check_id(obj["event"], "elevation_claim.event"),
            "claim": claim}


def _domain_family(dom: str) -> str:
    if dom == "git_epoch":
        return "git_epoch"
    if dom.startswith("utc_wall:"):
        return "utc_wall"
    if dom.startswith("monotonic:"):
        return "monotonic"
    return dom


def _compare(a_time: dict, b_time: dict):
    """Compare two temporal values. Returns
    ("before"|"after"|"overlap"|"noncomparable"|"missing", cross_machine).
    Intervals stay [earliest, latest] — never collapsed to a point
    (TEI-R7/R16)."""
    ia, ib = a_time["interval"], b_time["interval"]
    if ia is None or ib is None:
        return "missing", False
    da, db = a_time["domain"], b_time["domain"]
    if da == "declared_label" or db == "declared_label":
        return "noncomparable", False
    fa, fb = _domain_family(da), _domain_family(db)
    if fa != fb:
        return "noncomparable", False
    if fa == "monotonic" and da != db:
        return "noncomparable", False
    cross_machine = da != db
    if ia[1] < ib[0]:
        return "before", cross_machine
    if ib[1] < ia[0]:
        return "after", cross_machine
    return "overlap", cross_machine


class _Eval:
    """Single bounded evaluation pass. Findings are collected then
    deterministically ordered; bound exhaustion raises _LimitHit which the
    caller converts to a REFUSED result (never a silent partial)."""

    def __init__(self, norm: dict):
        self.events = {e["event_id"]: e for e in norm["events"]}
        self.edges = norm["causal_edges"]
        self.elevations = norm["elevation_claims"]
        self.findings = []
        self.work = 0

    def _step(self, n: int = 1) -> None:
        self.work += n
        if self.work > BOUNDS["traversal_work"]:
            raise _LimitHit("traversal_work")

    def _find(self, code: str, refs) -> None:
        if len(self.findings) >= BOUNDS["findings"]:
            raise _LimitHit("findings")
        self.findings.append(
            {"code": code, "event_refs": sorted(refs),
             "reason": S.bounded_reason(code.replace("_", " ").lower(), 128)}
        )

    def _require_order(self, a, b) -> None:
        """Require event a to precede event b under the A11 rules."""
        refs = [a["event_id"], b["event_id"]]
        res, cross = _compare(a["time"], b["time"])
        if res == "missing":
            self._find("MISSING_TEMPORAL_EVIDENCE", refs)
        elif res == "noncomparable":
            self._find("NONCOMPARABLE_CLOCK", refs)
        elif res == "after":
            if not cross:
                if a["time"]["domain"].startswith("monotonic:"):
                    self._find("NEGATIVE_ELAPSED", refs)
                else:
                    self._find("CAUSAL_VIOLATION", refs)
            else:
                # Cross-machine wall clock: a nominal reversal is a known
                # contradiction only when it exceeds the declared
                # uncertainty cover; otherwise uncertainty is preserved.
                ua = a["time"]["uncertainty"] or 0
                ub = b["time"]["uncertainty"] or 0
                gap = a["time"]["interval"][0] - b["time"]["interval"][1]
                if ua + ub > 0 and gap > (ua + ub) * _NS:
                    self._find("CAUSAL_VIOLATION", refs)
                else:
                    self._find("UNCERTAIN_SKEW", refs)
        elif res == "overlap":
            self._find("UNCERTAIN_SKEW", refs)
        # "before" -> satisfied; nothing to report.

    def _label_check(self, label_ev, target) -> None:
        refs = [label_ev["event_id"], target["event_id"]]
        if label_ev["time"]["domain"] != "declared_label":
            self._find("MISLABELED_KIND", refs)
            return
        tdom = target["time"]["domain"]
        if target["time"]["interval"] is None or tdom == "declared_label":
            self._find("NONCOMPARABLE_CLOCK", refs)
            return
        v = _parse_label_ns(label_ev["time"]["label"])
        if v is None or tdom.startswith("monotonic:"):
            self._find("LABEL_INCONSISTENCY", refs)
            return
        lo, hi = target["time"]["interval"]
        if v > hi:
            self._find("LABEL_INCONSISTENCY", refs)  # forward-dated label
        elif v < lo:
            self._find("LABEL_INCONSISTENCY", refs)  # backdated label
        # inside the declared interval -> consistent

    def _inheritance_check(self, child, source) -> None:
        refs = [child["event_id"], source["event_id"]]
        ca, sa = child.get("ci", {}), source.get("ci", {})
        if "attempt" not in ca or "attempt" not in sa:
            self._find("MISSING_TEMPORAL_EVIDENCE", refs)
            return
        if sa["attempt"] >= ca["attempt"]:
            self._find("ATTEMPT_ASSOCIATION_ERROR", refs)
            return
        # The declared disposition must honestly carry the inheritance —
        # an inherited result is never represented as freshly executed.
        if child.get("disposition") != "INHERITED_FROM_ATTEMPT":
            self._find("MISREPRESENTED_INHERITANCE", refs)
            return
        self._require_order(source, child)

    def _stop_check(self, trigger, inv) -> None:
        refs = [trigger["event_id"], inv["event_id"]]
        res, _cross = _compare(trigger["time"], inv["time"])
        if res == "missing":
            self._find("MISSING_TEMPORAL_EVIDENCE", refs)
        elif res == "noncomparable":
            self._find("NONCOMPARABLE_CLOCK", refs)
        elif res == "after":
            self._find("CAUSAL_VIOLATION", refs)
        elif res == "overlap":
            self._find("UNCERTAIN_SKEW", refs)
        else:
            # Invocation definitively after its stop trigger: the delay is
            # recorded — never inferred as immediate-stop compliance.
            self._find("DELAYED_STOP", refs)

    def run(self) -> None:
        order_adj = {}
        for e in self.edges:
            self._step()
            a = self.events.get(e["from"])
            b = self.events.get(e["to"])
            if a is None or b is None:
                self._find("INVALID_REFERENCE", [e["from"], e["to"]])
                continue
            if e["from"] == e["to"]:
                self._find("SELF_DEPENDENCY", [e["from"]])
                continue
            # An owner_ratification event is never an authorization source
            # (TEI-R14); an authoring label never satisfies an observed-
            # event requirement (authorization §19).
            if e["type"] in ("authorization_of", "reservation_of",
                             "invocation_of") and \
                    a["kind"] == "owner_ratification":
                self._find("MISLABELED_KIND", [a["event_id"]])
            if e["type"] in ("requires_before", "prerequisite_of") and (
                a["kind"] == "evidence_authoring"
                or a["time"]["provenance"] == "authoring_label"
                or a["time"]["domain"] == "declared_label"
            ):
                self._find("MISLABELED_KIND", [a["event_id"], b["event_id"]])
            if e["type"] in _FORWARD_ORDER:
                order_adj.setdefault(e["from"], []).append(e["to"])
            elif e["type"] in _REVERSE_ORDER:
                order_adj.setdefault(e["to"], []).append(e["from"])

        # Bounded iterative cycle detection over the effective ordering
        # graph (TEI-R17: cycles, self-dependency, contradictory ordering).
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {}
        for start in sorted(order_adj):
            if color.get(start, WHITE) != WHITE:
                continue
            color[start] = GRAY
            stack = [(start, iter(sorted(order_adj.get(start, []))))]
            while stack:
                self._step()
                node, it = stack[-1]
                nxt = next(it, None)
                if nxt is None:
                    color[node] = BLACK
                    stack.pop()
                    continue
                c = color.get(nxt, WHITE)
                if c == GRAY:
                    self._find("CYCLE", [start, nxt])
                elif c == WHITE:
                    color[nxt] = GRAY
                    stack.append((nxt, iter(sorted(order_adj.get(nxt, [])))))

        for e in self.edges:
            self._step()
            a = self.events.get(e["from"])
            b = self.events.get(e["to"])
            if a is None or b is None or e["from"] == e["to"]:
                continue
            if e["type"] in ("requires_before", "prerequisite_of",
                             "authorization_of", "reservation_of",
                             "invocation_of"):
                self._require_order(a, b)
            elif e["type"] in ("ratifies", "recovery_of"):
                # A ratification is never contemporaneous authorization:
                # it must follow the event it ratifies.
                self._require_order(b, a)
            elif e["type"] == "attempt_successor":
                ca, cb = a.get("ci", {}), b.get("ci", {})
                if "attempt" not in ca or "attempt" not in cb:
                    self._find("MISSING_TEMPORAL_EVIDENCE",
                               [a["event_id"], b["event_id"]])
                elif ca["attempt"] <= cb["attempt"]:
                    self._find("ATTEMPT_ASSOCIATION_ERROR",
                               [a["event_id"], b["event_id"]])
                else:
                    self._require_order(b, a)
            elif e["type"] == "inherited_from":
                self._inheritance_check(a, b)
            elif e["type"] == "label_of":
                self._label_check(a, b)
            elif e["type"] == "stop_trigger_of":
                self._stop_check(a, b)

        # Prohibited recovery claims (TEI-R13): a recovery event can never
        # supply a missing historical exit or replace the original record.
        for ev in self.events.values():
            self._step()
            if ev.get("supplies_missing_exit"):
                self._find("LIMITATION_ESCALATION", [ev["event_id"]])
            if ev.get("replaces") is not None:
                self._find("LIMITATION_ESCALATION", [ev["event_id"]])

        for c in self.elevations:
            self._step()
            ev = self.events.get(c["event"])
            if ev is None:
                self._find("INVALID_REFERENCE", [c["event"]])
                continue
            lim = ev.get("limitation")
            if lim is not None and c["claim"] in _FORBIDDEN_ELEVATIONS[lim]:
                self._find("LIMITATION_ESCALATION", [ev["event_id"]])
            elif lim is None and ev["time"]["provenance"] == "unknown":
                self._find("UNSUPPORTED_CLAIM", [ev["event_id"]])


def validate_input(obj) -> dict:
    """Strict structural validation of a tei-input/v1 record."""
    if not isinstance(obj, dict):
        _rej("input: not an object")
    allowed = {"schema", "eval_id", "events", "causal_edges",
               "elevation_claims", "metadata"}
    unknown = set(obj) - allowed
    if unknown:
        _rej(f"input: prohibited fields {sorted(unknown)}")
    for f in ("schema", "eval_id", "events"):
        if f not in obj:
            _rej(f"input: missing required field {f}")
    if obj["schema"] != INPUT_SCHEMA:
        _rej(f"input.schema: unsupported {_echo(obj['schema'])}")
    out = {"schema": INPUT_SCHEMA,
           "eval_id": _check_id(obj["eval_id"], "eval_id")}
    node_budget = [0]
    if "metadata" in obj:
        _check_number_nodes(obj["metadata"], 0, node_budget)
        out["metadata"] = obj["metadata"]

    events = obj["events"]
    if not isinstance(events, list):
        _rej("events: must be a list")
    if len(events) > BOUNDS["events"]:
        _rej("events: count bound exceeded")
    out_events = []
    seen = set()
    domains = set()
    unc_count = 0
    for ev in events:
        ne = validate_event(ev)
        if ne["event_id"] in seen:
            _rej(f"events: duplicate event_id {ne['event_id']!r}")
        seen.add(ne["event_id"])
        dom = ne["time"]["domain"]
        if dom not in ("missing", "declared_label"):
            domains.add(dom)
            if len(domains) > BOUNDS["clock_domains"]:
                _rej("clock_domains bound exceeded")
        if ne["time"]["uncertainty"] is not None:
            unc_count += 1
            if unc_count > BOUNDS["uncertainty_records"]:
                _rej("uncertainty_records bound exceeded")
        out_events.append(ne)
    out["events"] = out_events

    edges = obj.get("causal_edges", [])
    if not isinstance(edges, list):
        _rej("causal_edges: must be a list")
    if len(edges) > BOUNDS["causal_edges"]:
        _rej("causal_edges: count bound exceeded")
    out_edges = []
    seen_edges = set()
    for e in edges:
        ne = _check_edge(e)
        key = (ne["type"], ne["from"], ne["to"])
        if key in seen_edges:
            _rej("causal_edges: duplicate edge")
        seen_edges.add(key)
        out_edges.append(ne)
    out["causal_edges"] = out_edges

    elev = obj.get("elevation_claims", [])
    if not isinstance(elev, list):
        _rej("elevation_claims: must be a list")
    if len(elev) > BOUNDS["elevation_claims"]:
        _rej("elevation_claims: count bound exceeded")
    out["elevation_claims"] = [_check_elevation(c) for c in elev]

    if len(S.canonical_json_bytes(out)) > BOUNDS["input_bytes"]:
        _rej("input: byte bound exceeded")
    return out


def evaluate(input_obj) -> dict:
    """Pure deterministic temporal evaluation. Structural malformation
    raises TEIRejected; bound exhaustion yields a REFUSED result. The
    owner_acceptance dimension is always NOT_EVALUATED and a successful
    evaluation never implies completeness, execution success or owner
    acceptance (TEI-R18)."""
    norm = validate_input(input_obj)
    runner = _Eval(norm)
    refused = None
    try:
        runner.run()
    except _LimitHit as lh:
        refused = lh.bound
        runner.findings.append(
            {"code": "LIMIT_EXCEEDED", "event_refs": [],
             "reason": f"bound exhausted: {lh.bound}"}
        )

    findings = sorted(runner.findings,
                      key=lambda f: (f["code"], f["event_refs"]))
    codes = {f["code"] for f in findings}
    completeness = "REFUSED_LIMIT_EXCEEDED" if refused else "COMPLETE"

    if "NEGATIVE_ELAPSED" in codes:
        tcons = "NEGATIVE_ELAPSED"
    elif "CAUSAL_VIOLATION" in codes:
        tcons = "CAUSAL_VIOLATION"
    elif "LABEL_INCONSISTENCY" in codes:
        tcons = "LABEL_INCONSISTENCY"
    elif "NONCOMPARABLE_CLOCK" in codes:
        tcons = "NONCOMPARABLE_CLOCK"
    elif "MISSING_TEMPORAL_EVIDENCE" in codes:
        tcons = "MISSING_TEMPORAL_EVIDENCE"
    elif "UNSUPPORTED_ORDERING" in codes or "UNSUPPORTED_CLAIM" in codes \
            or "MISREPRESENTED_INHERITANCE" in codes \
            or "ATTEMPT_ASSOCIATION_ERROR" in codes:
        tcons = "UNSUPPORTED_ORDERING"
    elif "UNCERTAIN_SKEW" in codes:
        tcons = "UNCERTAIN_SKEW"
    elif "DELAYED_STOP" in codes or "MISLABELED_KIND" in codes:
        tcons = "AMBIGUOUS_CHRONOLOGY"
    else:
        tcons = "CONSISTENT"

    if "SELF_DEPENDENCY" in codes:
        ccons = "SELF_DEPENDENCY"
    elif "CYCLE" in codes:
        ccons = "CYCLE"
    elif "INVALID_REFERENCE" in codes:
        ccons = "INVALID_REFERENCE"
    elif "MISREPRESENTED_INHERITANCE" in codes:
        ccons = "MISREPRESENTED_INHERITANCE"
    elif "ATTEMPT_ASSOCIATION_ERROR" in codes or \
            "CAUSAL_VIOLATION" in codes or "NEGATIVE_ELAPSED" in codes:
        ccons = "CONTRADICTORY"
    elif "UNSUPPORTED_CLAIM" in codes or "UNSUPPORTED_ORDERING" in codes:
        ccons = "UNSUPPORTED_CLAIM"
    else:
        ccons = "CONSISTENT"

    hist = ("ESCALATION_DETECTED" if "LIMITATION_ESCALATION" in codes
            else "PRESERVED")
    unc = "PRESENT" if codes & {
        "UNCERTAIN_SKEW", "MISSING_TEMPORAL_EVIDENCE", "NONCOMPARABLE_CLOCK"
    } else "NONE"

    result = {
        "schema": RESULT_SCHEMA,
        "eval_id": norm["eval_id"],
        "dimensions": {
            "input_structural_validity": "VALID",
            "evaluation_completeness": completeness,
            "temporal_consistency": tcons,
            "temporal_uncertainty": unc,
            "causal_consistency": ccons,
            "historical_limitations": hist,
            "owner_acceptance": "NOT_EVALUATED",
        },
        "findings": findings,
        "bounds": dict(BOUNDS),
    }
    result["result_digest"] = result_digest(result)
    if len(S.canonical_json_bytes(result)) > BOUNDS["result_bytes"]:
        # The result itself stays bounded: collapse findings to a single
        # marker rather than exceed the ceiling.
        result["findings"] = [
            {"code": "LIMIT_EXCEEDED", "event_refs": [],
             "reason": "result findings exceed result bound"}
        ]
        result["result_digest"] = result_digest(result)
    return result
