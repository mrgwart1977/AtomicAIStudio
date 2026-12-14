"""REHP-1E integrated foundation verification runner.

Orchestrates the ratified-boundary ``integrated-verify-input/v1`` ->
``integrated-verify-result/v1`` verification: validates the independently
supplied input, performs cross-record binding-consistency checks,
performs bounded observation through the ratified
``evidence_observe.observe()`` contract when an observation section is
supplied, composes the ratified ``aec_eval.evaluate_integrated()``
evaluation, and emits a deterministic integrated verdict record with an
optional create-only publication of the verdict bytes.

Properties (proposed REHP-1E contract, DEC-REHP1E0-OD77):
- Composition only: no duplicated AEC/TEI/observation/environment or
  publication engines; every component is invoked through its ratified
  supported interface.
- Non-authority: ``owner_acceptance`` is the hard-coded literal
  ``NOT_EVALUATED``; a verification verdict grants nothing.
- Fail-closed: a mandatory failure, missing mandatory evidence, unknown
  mandatory state, malformed evidence, integrity mismatch or binding
  mismatch never produces PASS.  A conflict never conceals an
  independently established mandatory failure, and a cancellation is
  never represented as successful nonapplicability.
- Determinism: no time, environment or I/O reads in the evaluation path;
  equivalent inputs produce an identical semantic verdict payload.
  Occurrence metadata (publication outcome) is carried in a dedicated
  section outside the result digest scope.
- Bounded: input <= 1 MiB canonical bytes, findings <= 2048, serialized
  result <= 256 KiB; exhaustion yields REFUSED, never truncation that
  masquerades as complete.
- Synthetic boundary: direct-child synthetic scope only; no process
  containment, no production execution, no network access.
- Evidence integrity: supplied records are structurally validated before
  consumption; evaluated bytes are the verified bytes for file-backed
  evidence because measurement happens inside the bounded observer.

Permitted project dependencies: aec_eval, evidence_observe, uem,
evidence_schema, publication.  No execution-authority, command-dispatch
or production-activation imports.
"""

from __future__ import annotations

import os

from . import aec_eval, publication, uem
from . import evidence_observe as eo
from . import evidence_schema as S

INPUT_SCHEMA = "integrated-verify-input/v1"
RESULT_SCHEMA = "integrated-verify-result/v1"

# Ratified B15-consistent ceilings (bounded, never weakened).
BOUNDS = {
    "input_bytes": 1048576,
    "findings": 2048,
    "result_bytes": 262144,
    "supplied_records": 4096,
    "binding_values": 64,
    "nodeids": 65536,
    "nodeid_chars": 4096,
    "identity_chars": 128,
    "string_bytes": 4096,
    "publish_bytes": 262144,
}

BINDING_DIMENSIONS = (
    "commit", "tree", "run", "attempt", "job", "interpreter",
    "env_key", "collection_identity", "inventory_identity",
    "evidence_schema", "manifest_digest", "policy_digest",
    "custody_manifest_sha256",
)

BINDING_STATES = frozenset(
    {"verified", "mismatched", "unverified", "inconsistent", "not_supplied"}
)

VERDICTS = frozenset({"PASS", "FAIL", "INCONCLUSIVE", "REFUSED"})

# Findings that represent independently established mandatory failures:
# their presence forces verdict FAIL.
FAILURE_CODES = frozenset({
    "EVALUATOR_FAILURE",
    "AUTHORIZATION_VIOLATION",
    "ACCEPTANCE_SELF_ASSERTION",
    "POST_STOP_PROGRESSION",
    "POST_STOP_EVIDENCE",
    "REQUIRED_MISSING",
    "CONDITIONAL_MISSING",
    "MANIFEST_SET_MISMATCH",
    "IDENTITY_MISMATCH",
    "CONFLICTING_IDENTITY",
    "CONFLICTING_OBSERVATION",
    "BINDING_MISMATCH",
    "UNEXPECTED_SKIP",
    "ENVIRONMENT_TRANSITIONED",
})

# Findings that represent unknown/unobservable mandatory state: they can
# never qualify as verified and force INCONCLUSIVE (never PASS, never a
# fabricated FAIL where no failure was established).
INCONCLUSIVE_CODES = frozenset({
    "DUPLICATE_IDENTITY",
    "UNKNOWN_EXIT",
    "MISSING_TERMINAL_EVIDENCE",
    "PUBLICATION_INTERRUPTED",
    "INVALID_EXCEPTION",
    "INVALID_RECOVERY_ASSOCIATION",
    "STALE_READINESS",
    "UNEXPECTED_EXTRA",
    "REQUIRED_BINDING_UNVERIFIED",
    "UNSUPPORTED_INPUT",
    "CONTRADICTORY_INPUT",
})

# Deterministic severity ordering shared with the ratified evaluator
# convention; unknown codes sort at component rank.
_FINDING_RANKS = dict(aec_eval.FINDING_RANKS)
_FINDING_RANKS.update(
    {
        "BINDING_MISMATCH": 26,
        "REQUIRED_BINDING_UNVERIFIED": 20,
    }
)
_COMPONENT_RANK = aec_eval.COMPONENT_RANK


class IVRejected(ValueError):
    """Fail-closed structural malformation (never a partial result)."""


class _LimitHit(Exception):
    def __init__(self, bound: str):
        super().__init__(bound)
        self.bound = bound


def _rej(msg: str) -> None:
    raise IVRejected(msg)


def _is_str(v) -> bool:
    return isinstance(v, str)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _check_text(v, name: str) -> str:
    if not _is_str(v):
        _rej(f"{name}: string required")
    if len(v.encode("utf-8")) > BOUNDS["string_bytes"]:
        _rej(f"{name}: string bound exceeded")
    return v


def _check_id(v, name: str) -> str:
    if not _is_str(v) or not v:
        _rej(f"{name}: identifier required")
    if len(v) > BOUNDS["identity_chars"]:
        _rej(f"{name}: identity bound exceeded")
    return v


def _check_digest(v, name: str) -> str:
    if not _is_str(v) or not S.HEX64_RE.match(v):
        _rej(f"{name}: sha256 hex required")
    return v


def _finding(code: str, refs, reason: str) -> dict:
    return {
        "code": code,
        "refs": sorted(r for r in refs if isinstance(r, str)),
        "reason": S.bounded_reason(reason, BOUNDS["string_bytes"]),
    }


# -- input contract -------------------------------------------------------


def _check_occurrence(obj) -> dict:
    if obj is None:
        return {}
    if not isinstance(obj, dict):
        _rej("occurrence: object required")
    unknown = set(obj) - {"exec_ref", "ci", "commit", "tree"}
    if unknown:
        _rej(f"occurrence: unknown fields {sorted(unknown)}")
    out = {}
    if obj.get("exec_ref") is not None:
        out["exec_ref"] = _check_id(obj["exec_ref"], "occurrence.exec_ref")
    if obj.get("commit") is not None:
        out["commit"] = _check_text(obj["commit"], "occurrence.commit")
    if obj.get("tree") is not None:
        out["tree"] = _check_text(obj["tree"], "occurrence.tree")
    ci = obj.get("ci")
    if ci is not None:
        if not isinstance(ci, dict) or not set(ci) <= {"run", "attempt", "job"}:
            _rej("occurrence.ci: unknown fields")
        nci = {}
        if ci.get("run") is not None:
            nci["run"] = _check_text(str(ci["run"]), "occurrence.ci.run")
        if ci.get("attempt") is not None:
            nci["attempt"] = _check_text(str(ci["attempt"]),
                                         "occurrence.ci.attempt")
        if ci.get("job") is not None:
            nci["job"] = _check_text(ci["job"], "occurrence.ci.job")
        out["ci"] = nci
    return out


def _check_expected_bindings(obj) -> dict:
    if obj is None:
        return {}
    if not isinstance(obj, dict):
        _rej("expected_bindings: object required")
    unknown = set(obj) - set(BINDING_DIMENSIONS)
    if unknown:
        _rej(f"expected_bindings: unknown dimensions {sorted(unknown)}")
    out = {}
    for k, v in obj.items():
        if k == "evidence_schema":
            if not isinstance(v, list) or len(v) > BOUNDS["binding_values"]:
                _rej("expected_bindings.evidence_schema: list within bound")
            out[k] = [
                _check_text(x, "expected_bindings.evidence_schema[]")
                for x in v
            ]
        elif k == "interpreter":
            if not isinstance(v, dict):
                _rej("expected_bindings.interpreter: object required")
            out[k] = v
        elif k in ("run", "attempt"):
            out[k] = _check_text(str(v), f"expected_bindings.{k}")
        else:
            out[k] = _check_text(v, f"expected_bindings.{k}")
    return out


def _check_collection(obj) -> dict:
    if obj is None:
        return {}
    if not isinstance(obj, dict):
        _rej("collection: object required")
    unknown = set(obj) - {"nodeids", "canonical_set_sha256",
                          "collection_order_sha256"}
    if unknown:
        _rej(f"collection: unknown fields {sorted(unknown)}")
    out = {}
    if obj.get("nodeids") is not None:
        ids = obj["nodeids"]
        if not isinstance(ids, list) or len(ids) > BOUNDS["nodeids"]:
            _rej("collection.nodeids: list within bound required")
        seen = set()
        for n in ids:
            if not _is_str(n) or len(n) > BOUNDS["nodeid_chars"]:
                _rej("collection.nodeids[]: string within bound required")
            if n in seen:
                _rej("collection.nodeids: duplicate identity")
            seen.add(n)
        out["nodeids"] = list(ids)
    for k in ("canonical_set_sha256", "collection_order_sha256"):
        if obj.get(k) is not None:
            out[k] = _check_digest(obj[k], f"collection.{k}")
    return out


def _check_custody(obj) -> dict:
    if obj is None:
        return {}
    if not isinstance(obj, dict):
        _rej("custody: object required")
    unknown = set(obj) - {"manifest_sha256"}
    if unknown:
        _rej(f"custody: unknown fields {sorted(unknown)}")
    out = {}
    if obj.get("manifest_sha256") is not None:
        out["manifest_sha256"] = _check_digest(
            obj["manifest_sha256"], "custody.manifest_sha256")
    return out


def _check_observation_section(obj) -> dict | None:
    if obj is None:
        return None
    if not isinstance(obj, dict):
        _rej("observation: object required")
    unknown = set(obj) - {"root", "plan", "session_id"}
    if unknown:
        _rej(f"observation: unknown fields {sorted(unknown)}")
    if obj.get("root") is None or obj.get("plan") is None:
        _rej("observation: root and plan required")
    out = {
        "root": _check_text(obj["root"], "observation.root"),
        "plan": obj["plan"],
        "session_id": _check_id(obj.get("session_id", "obs"),
                                "observation.session_id"),
    }
    try:
        eo.validate_plan(out["plan"])  # early fail-closed on bad plans
    except eo.ObserveError as exc:
        _rej(f"observation.plan: {exc.code} {exc.reason}")
    return out


def _check_publish(obj) -> dict | None:
    if obj is None:
        return None
    if not isinstance(obj, dict):
        _rej("publish: object required")
    unknown = set(obj) - {"dest_dir", "filename"}
    if unknown:
        _rej(f"publish: unknown fields {sorted(unknown)}")
    if obj.get("dest_dir") is None or obj.get("filename") is None:
        _rej("publish: dest_dir and filename required")
    return {
        "dest_dir": _check_text(obj["dest_dir"], "publish.dest_dir"),
        "filename": _check_text(obj["filename"], "publish.filename"),
    }


def validate_input(obj) -> dict:
    """Strict ``integrated-verify-input/v1`` validation; fail-closed."""
    if not isinstance(obj, dict):
        _rej("input: not an object")
    allowed = {
        "schema", "verify_id", "occurrence", "requirements",
        "authority_declarations", "expected_scope", "supplied_records",
        "expected_bindings", "required_bindings", "collection", "custody",
        "observation", "publish", "bounds",
    }
    unknown = set(obj) - allowed
    if unknown:
        _rej(f"input: prohibited fields {sorted(unknown)}")
    if obj.get("schema") != INPUT_SCHEMA:
        _rej("input.schema: unsupported")
    if len(S.canonical_json_bytes(obj)) > BOUNDS["input_bytes"]:
        raise _LimitHit("input_bytes")

    norm = {
        "schema": INPUT_SCHEMA,
        "verify_id": _check_id(obj.get("verify_id"), "verify_id"),
        "occurrence": _check_occurrence(obj.get("occurrence")),
        "requirements": obj.get("requirements"),
        "authority_declarations": obj.get("authority_declarations"),
        "expected_scope": obj.get("expected_scope"),
        "supplied_records": obj.get("supplied_records"),
        "expected_bindings": _check_expected_bindings(
            obj.get("expected_bindings")),
        "required_bindings": [],
        "collection": _check_collection(obj.get("collection")),
        "custody": _check_custody(obj.get("custody")),
        "observation": _check_observation_section(obj.get("observation")),
        "publish": _check_publish(obj.get("publish")),
        "bounds": {},
    }
    if norm["requirements"] is None:
        _rej("requirements: required")
    if norm["expected_scope"] is None:
        _rej("expected_scope: required")
    if norm["supplied_records"] is None:
        _rej("supplied_records: required")
    if not isinstance(norm["supplied_records"], dict):
        _rej("supplied_records: object required")

    rb = obj.get("required_bindings")
    if rb is not None:
        if not isinstance(rb, list):
            _rej("required_bindings: list required")
        for d in rb:
            if d not in BINDING_DIMENSIONS:
                _rej(f"required_bindings: unknown dimension {d!r}")
        norm["required_bindings"] = list(rb)

    # Evidence integrity before consumption: every supplied record must be
    # a well-formed object, must not carry requirement-definition fields
    # (enforced again inside the evaluator), and must carry a declared
    # string schema when a schema field is present at all.
    allowed_keys = set(aec_eval._SUPPLIED_KEYS)
    for k, v in norm["supplied_records"].items():
        if k not in allowed_keys:
            _rej(f"supplied_records: unknown field {k!r}")
        if not isinstance(v, list) or len(v) > BOUNDS["supplied_records"]:
            _rej(f"supplied_records.{k}: list within bound required")
        for rec in v:
            if not isinstance(rec, dict):
                _rej(f"supplied_records.{k}[]: object required")
            try:
                aec_eval._reject_embedded(rec, f"supplied_records.{k}[]")
            except aec_eval.AECEvalRejected as exc:
                _rej(str(exc))
            if "schema" in rec and not _is_str(rec["schema"]):
                _rej(f"supplied_records.{k}[].schema: string required")

    b = obj.get("bounds")
    if b is not None:
        if not isinstance(b, dict):
            _rej("bounds: object required")
        for k, v in b.items():
            if k not in BOUNDS:
                _rej(f"bounds: unknown bound {k!r}")
            if not _is_int(v) or v < 1:
                _rej(f"bounds.{k}: positive integer required")
            if v > BOUNDS[k]:
                _rej(f"bounds.{k}: exceeds ceiling")
            norm["bounds"][k] = v
    return norm


def input_digest(input_obj) -> str:
    return S.sha256_bytes(S.canonical_json_bytes(input_obj))


def _digest_omit(obj, fields) -> str:
    c = {k: v for k, v in obj.items() if k not in fields}
    return S.sha256_bytes(S.canonical_json_bytes(c))


# -- nodeid digests (OD-E0-01 ratified recipes) ----------------------------


def canonical_set_sha256(nodeids) -> str:
    """``nodeid-set-lf-utf8/v1``: codepoint-sorted unique identities,
    LF-joined, UTF-8, no trailing newline, SHA-256."""
    ids = list(nodeids)
    if len(ids) != len(set(ids)):
        _rej("nodeids: duplicate identities rejected")
    return S.sha256_bytes("\n".join(sorted(ids)).encode("utf-8"))


def collection_order_sha256(nodeids) -> str:
    """``nodeid-order-lf-utf8/v1``: emitted-order identities, LF-joined,
    UTF-8, no trailing newline, SHA-256."""
    ids = list(nodeids)
    if len(ids) != len(set(ids)):
        _rej("nodeids: duplicate identities rejected")
    return S.sha256_bytes("\n".join(ids).encode("utf-8"))


# -- binding consistency ----------------------------------------------------


def _env_records(norm: dict) -> list:
    return [r for r in norm["supplied_records"].get("environment_records", [])
            if isinstance(r, dict)]


def _gather_binding_values(norm: dict) -> dict:
    """Collect per-dimension values from independently supplied expected
    bindings, occurrence-asserted values and values carried by supplied
    records.  Each value carries a provenance class."""
    vals = {d: [] for d in BINDING_DIMENSIONS}
    exp = norm["expected_bindings"]
    occ = norm["occurrence"]

    def put(dim, value, cls, ref):
        vals[dim].append({"value": value, "class": cls, "ref": ref})

    for dim in exp:
        put(dim, exp[dim], "expected", "expected_bindings")

    if occ.get("commit") is not None:
        put("commit", occ["commit"], "asserted", "occurrence.commit")
    if occ.get("tree") is not None:
        put("tree", occ["tree"], "asserted", "occurrence.tree")
    ci = occ.get("ci") or {}
    for dim in ("run", "attempt", "job"):
        if ci.get(dim) is not None:
            put(dim, ci[dim], "asserted", f"occurrence.ci.{dim}")

    def rec_binding(rec, ref):
        # Binding detail may be carried by (a) a REHP-1D-style `binding`
        # section, (b) the IV-contract free-form `components` section, or
        # (c) a nested full environment record under either.
        sources = []
        for key in ("binding", "components"):
            if isinstance(rec.get(key), dict):
                sources.append((rec[key], f"{ref}.{key}"))
        for src, sref in list(sources):
            nested = src.get("env_record")
            if isinstance(nested, dict):
                sources.append((nested, f"{sref}.env_record"))
                nb = nested.get("binding")
                if isinstance(nb, dict):
                    sources.append((nb, f"{sref}.env_record.binding"))
        for src, sref in sources:
            for dim, key in (("commit", "commit"), ("tree", "tree"),
                             ("run", "ci_run_id"), ("attempt", "ci_attempt"),
                             ("job", "ci_job"), ("env_key", "env_key"),
                             ("interpreter", "interpreter")):
                if src.get(key) is not None:
                    put(dim, src[key], "observed", f"{sref}.{key}")
            for key in ("resolved_inventory_sha256", "inventory_sha256"):
                if src.get(key) is not None:
                    put("inventory_identity", src[key], "observed",
                        f"{sref}.{key}")
            inv = src.get("resolved_inventory")
            if isinstance(inv, dict) and inv.get("sha256") is not None:
                put("inventory_identity", inv["sha256"], "observed",
                    f"{sref}.resolved_inventory.sha256")
        if rec.get("env_key") is not None:
            put("env_key", rec["env_key"], "observed", f"{ref}.env_key")
        if rec.get("interpreter") is not None:
            put("interpreter", rec["interpreter"], "observed",
                f"{ref}.interpreter")
        inv = rec.get("resolved_inventory")
        if isinstance(inv, dict) and inv.get("sha256") is not None:
            put("inventory_identity", inv["sha256"], "observed",
                f"{ref}.resolved_inventory.sha256")

    for k, records in norm["supplied_records"].items():
        for i, rec in enumerate(records):
            ref = f"{k}[{i}]"
            if k == "environment_records":
                rec_binding(rec, ref)
            elif k == "ci_records":
                if rec.get("run") is not None:
                    put("run", str(rec["run"]), "asserted", f"{ref}.run")
                if rec.get("attempt") is not None:
                    put("attempt", str(rec["attempt"]), "asserted",
                        f"{ref}.attempt")
                if rec.get("job") is not None:
                    put("job", rec["job"], "asserted", f"{ref}.job")
                for j in rec.get("jobs") or []:
                    if isinstance(j, dict) and j.get("job_id") is not None:
                        put("job", j["job_id"], "asserted",
                            f"{ref}.jobs[].job_id")
            elif k == "uem_manifests":
                if rec.get("manifest_digest") is not None:
                    put("manifest_digest", rec["manifest_digest"],
                        "asserted", f"{ref}.manifest_digest")
                if isinstance(rec.get("artifacts"), list):
                    put("manifest_digest", uem.manifest_digest(rec),
                        "derived", f"{ref}#recomputed")
            for dim, key in (("policy_digest", "policy_digest"),
                             ("inventory_identity", "inventory_sha256"),
                             ("env_key", "env_key"),
                             ("commit", "commit"), ("tree", "tree")):
                if k != "environment_records" and rec.get(key) is not None:
                    put(dim, rec[key], "asserted", f"{ref}.{key}")

    coll = norm["collection"]
    if coll.get("nodeids") is not None:
        put("collection_identity", canonical_set_sha256(coll["nodeids"]),
            "derived", "collection.nodeids#set")
    if coll.get("canonical_set_sha256") is not None:
        put("collection_identity", coll["canonical_set_sha256"],
            "asserted", "collection.canonical_set_sha256")
    cust = norm["custody"]
    if cust.get("manifest_sha256") is not None:
        put("custody_manifest_sha256", cust["manifest_sha256"],
            "asserted", "custody.manifest_sha256")

    # evidence_schema: expected value is a list of allowed schema ids;
    # record-carried values are the schema fields on supplied records.
    schema_seen = sorted({
        rec["schema"]
        for records in norm["supplied_records"].values()
        for rec in records
        if isinstance(rec, dict) and isinstance(rec.get("schema"), str)
    })
    if schema_seen:
        put("evidence_schema", schema_seen, "asserted",
            "supplied_records.*.schema")
    return vals


def _binding_report(norm: dict, findings: list) -> dict:
    vals = _gather_binding_values(norm)
    # collection_order_sha256 is an evidence field, not a binding
    # dimension: asserted order digests are consistency-checked against
    # the derived digest here rather than entering the dimension report.
    coll = norm["collection"]
    if coll.get("collection_order_sha256") is not None:
        if coll.get("nodeids") is not None:
            if collection_order_sha256(coll["nodeids"]) != \
                    coll["collection_order_sha256"]:
                findings.append(_finding(
                    "BINDING_MISMATCH", ["collection.collection_order_sha256"],
                    "collection.collection_order_sha256: asserted order "
                    "digest does not match the derived nodeid-order digest"))
        else:
            findings.append(_finding(
                "UNSUPPORTED_INPUT", ["collection.collection_order_sha256"],
                "collection.collection_order_sha256: order digest asserted "
                "without node IDs; derivation unavailable, field "
                "unverifiable"))
    exp = norm["expected_bindings"]
    required = set(norm["required_bindings"])
    report = {}
    for dim in BINDING_DIMENSIONS:
        entries = vals[dim]
        expected = exp.get(dim)
        if expected is None:
            expected_present = False
        else:
            expected_present = True
        record_vals = [
            e for e in entries if e["class"] in
            ("observed", "asserted", "derived")
        ]
        distinct = {S.canonical_json_bytes(e["value"]) for e in record_vals}
        if expected is None and not record_vals:
            report[dim] = {"state": "not_supplied", "values": []}
            continue
        state = None
        if len(distinct) > 1:
            state = "inconsistent" if expected is None else "mismatched"
        elif expected_present:
            if not record_vals:
                state = "unverified"
            else:
                rv = record_vals[0]["value"]
                if dim == "evidence_schema":
                    state = "verified" if all(
                        s in expected for s in rv) else "mismatched"
                else:
                    state = ("verified"
                             if S.canonical_json_bytes(rv)
                             == S.canonical_json_bytes(expected)
                             else "mismatched")
        else:
            state = "unverified"
        if state in ("mismatched", "inconsistent"):
            findings.append(_finding(
                "BINDING_MISMATCH", [dim],
                f"binding dimension {dim}: conflicting values"))
        if dim in required and state != "verified":
            findings.append(_finding(
                "REQUIRED_BINDING_UNVERIFIED", [dim],
                f"required binding {dim}: state {state} (never qualifies "
                "as verified)"))
        report[dim] = {
            "state": state,
            "required": dim in required,
            "values": [
                {"class": e["class"], "ref": e["ref"],
                 "value": e["value"]}
                for e in entries
            ],
        }
    return report


# -- observation projection ----------------------------------------------


def _run_observation(norm: dict) -> tuple:
    """Run the bounded observer and project its emitted records into the
    evaluator's ``observation`` section.  Returns (observation_section,
    observe_result)."""
    sec = norm["observation"]
    if sec is None:
        return None, None
    obs = eo.observe(sec["root"], sec["plan"])
    records = []
    for r in obs["records"]:
        nr = {
            "schema": "observe-record/v1",
            "identity": r["artifact_identity"],
            "kind": r["kind"],
            "seq": r["observed_seq"],
            "status": r["status"],
            "containment_ok": r["containment_ok"],
            "size_bytes": r["size_bytes"],
            "digest": r["digest"],
            "digest_disclosed": r["digest_disclosed"],
        }
        if r.get("mtime_iso8601") is not None:
            nr["mtime_iso8601"] = r["mtime_iso8601"]
        records.append(nr)
    return {
        "plan_digest": obs["observation_plan_digest"],
        "session_id": sec["session_id"],
        "records": records,
    }, obs


# -- integrated verification ------------------------------------------------


def _sort_findings(findings: list) -> list:
    return sorted(
        findings,
        key=lambda f: (_FINDING_RANKS.get(f["code"], _COMPONENT_RANK),
                       f["code"], f["refs"]),
    )


def verify_integrated(input_obj) -> dict:
    """Integrated verification entry point.

    Validates ``integrated-verify-input/v1``, runs binding-consistency
    checks, performs the optional bounded observation, composes
    ``aec_eval.evaluate_integrated`` and emits
    ``integrated-verify-result/v1``.  Malformation raises
    ``IVRejected``; internal component failure is contained as
    ``verdict = REFUSED``; ``owner_acceptance`` is always the literal
    ``NOT_EVALUATED``.
    """
    try:
        norm = validate_input(input_obj)
    except _LimitHit as exc:
        raise IVRejected(f"input bound exceeded: {exc.bound}") from exc

    findings: list = []
    binding = _binding_report(norm, findings)

    observation_section = None
    observe_result = None
    observation_error = None
    if norm["observation"] is not None:
        try:
            observation_section, observe_result = _run_observation(norm)
        except eo.ObserveError as exc:
            observation_error = {
                "code": exc.code,
                "reason": S.bounded_reason(exc.reason,
                                         BOUNDS["string_bytes"]),
            }
            findings.append(_finding(
                "UNSUPPORTED_INPUT", [],
                f"observation stage refused: {exc.code}"))

    eval_input = {
        "schema": aec_eval.INPUT_SCHEMA,
        "eval_id": norm["verify_id"],
        "requirements": norm["requirements"],
        "expected_scope": norm["expected_scope"],
        "supplied_records": norm["supplied_records"],
    }
    if norm["authority_declarations"] is not None:
        eval_input["authority_declarations"] = norm["authority_declarations"]
    if observation_section is not None:
        eval_input["observation"] = observation_section

    eval_result = None
    eval_error = None
    try:
        eval_result = aec_eval.evaluate_integrated(eval_input)
        findings += list(eval_result.get("findings", []))
    except aec_eval.AECEvalRejected as exc:
        findings.append(_finding(
            "UNSUPPORTED_INPUT", [], f"evaluator input rejected: {exc}"))
        eval_error = f"input rejected: {exc}"
    except Exception as exc:  # contained internal evaluation error
        eval_error = f"evaluator failure: {type(exc).__name__}"
        findings.append(_finding("EVALUATOR_FAILURE", [], eval_error))

    if len(findings) > BOUNDS["findings"]:
        findings = findings[: BOUNDS["findings"]]
        findings.append(_finding("LIMIT_EXCEEDED", [], "findings bound"))
    findings = _sort_findings(findings)

    codes = {f["code"] for f in findings}
    eval_status = (
        eval_result["integrated_dimensions"]["evaluation_status"]
        if eval_result is not None else "REFUSED"
    )
    coverage = (
        eval_result.get("coverage_disclosure", {})
        if eval_result is not None else {}
    )
    partial_required = bool(
        coverage.get("partially_evaluated") or coverage.get("unevaluated")
    )

    if eval_error is not None or observation_error is not None \
            or eval_status in ("REFUSED", "EVALUATOR_FAILURE"):
        verdict = "REFUSED"
    elif codes & FAILURE_CODES:
        verdict = "FAIL"
    elif codes or eval_status != "COMPLETE" or partial_required:
        verdict = "INCONCLUSIVE"
    else:
        verdict = "PASS"

    result = {
        "schema": RESULT_SCHEMA,
        "verify_id": norm["verify_id"],
        "input_digest": input_digest(input_obj),
        "verdict": verdict,
        "evaluation_status": eval_status,
        "component_results": {
            "aec_eval_result": eval_result,
            "observation_result": observe_result,
            "binding_report": binding,
        },
        "findings": findings,
        "occurrence": norm["occurrence"],
        "owner_acceptance": "NOT_EVALUATED",
        "provenance": {
            "eval_input_digest": aec_eval.input_digest(eval_input),
            "observation_plan_digest":
                observation_section["plan_digest"]
                if observation_section is not None else None,
            "schema_set": [INPUT_SCHEMA, RESULT_SCHEMA]
            + aec_eval.SCHEMA_SET
            + [eo.PLAN_SCHEMA, eo.RECORD_SCHEMA],
        },
        "limitations": [
            ("verification verdict is readiness information only; owner "
             "acceptance is a separate owner-facing operation"),
            ("binding equality does not attest independent provenance; "
             "shared-principal and candidate-controlled workflow "
             "limitations preserved"),
            ("residual TOCTOU disclosed by the observer is preserved, "
             "never claimed away"),
        ],
        "bounds": dict(BOUNDS),
    }
    result["result_digest"] = _digest_omit(result, {"result_digest"})
    if len(S.canonical_json_bytes(result)) > BOUNDS["result_bytes"]:
        result["findings"] = [
            _finding("LIMIT_EXCEEDED", [], "result bound exceeded")]
        result["result_digest"] = _digest_omit(result, {"result_digest"})
    return result


def result_bytes(result: dict) -> bytes:
    return S.canonical_json_bytes(result) + b"\n"


def publish_result(result: dict, publish: dict) -> dict:
    """Create-only publication of the verdict record bytes through the
    ratified publication primitives.  Reported separately from the
    verification verdict: a successful evaluation with unsuccessful
    publication is not a successfully retained verification result."""
    data = result_bytes(result)
    if len(data) > BOUNDS["publish_bytes"]:
        return {"status": "refused", "reason": "result exceeds bound"}
    dest_dir = publish["dest_dir"]
    dest = os.path.join(dest_dir, publish["filename"])
    tmp = None
    try:
        tmp = publication.create_temp(dest_dir, "ivres-", data,
                                      BOUNDS["publish_bytes"])
        out = publication.publish_final(tmp, dest, dest_dir)
        return {
            "status": "published",
            "path": out["path"],
            "sha256": out["sha256"],
            "size": out["size"],
            "publication": out["publication"],
        }
    except publication.PublicationConflict:
        return {"status": "conflict", "reason": "destination exists"}
    except publication.PublicationUnsupported as exc:
        return {"status": "unsupported", "reason": str(exc)[:256]}
    except publication.PublicationRefused as exc:
        return {"status": "refused", "reason": str(exc)[:256]}
    except OSError as exc:
        return {"status": "error", "reason": f"os error: {exc.errno}"}
    finally:
        if tmp is not None:
            try:
                if os.path.lexists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass


def run(input_obj) -> dict:
    """Full integrated verification run: verdict + optional create-only
    publication.  Evaluation and publication outcomes are reported
    separately."""
    result = verify_integrated(input_obj)
    norm_pub = _check_publish(input_obj.get("publish")) \
        if isinstance(input_obj, dict) else None
    result["publication_outcome"] = (
        publish_result(result, norm_pub) if norm_pub is not None else
        {"status": "not_requested"})
    return result
