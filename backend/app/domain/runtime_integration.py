"""U-5d-0b Phase beta-3-B3.4 — controlled synthetic acquisition-to-
installation integration coordinator (internal operation evidence;
NO public contract, no persistence).

ISOLATED FOUNDATION. Nothing in this module contacts a network,
reads a production runtime/model directory, enrolls a reference,
executes a runtime or activates production behavior. The coordinator
performs one bounded in-process synthetic operation: a GENUINE
racq:v0 acquire() invocation followed — only after a verified
internal handoff — by a GENUINE rgen:v0 install() invocation using
the existing isolated foundations unchanged. No coordinator logic
re-implements acquisition or installation internals.

Trust boundary (bounded synthetic operation custody):
- Supplied synthetic authority: EXACT-TYPE
  SyntheticAcquisitionAuthority required — subclasses and structural
  lookalikes refuse. The IDENTICAL caller-supplied instance is held
  for the whole operation; the coordinator never reconstructs a
  substitute authority. Association evidence only — exact-type
  validation is NOT authenticated authority issuance, a credential,
  a signature check or a defense against arbitrary in-process
  Python.
- Immutable supplied-snapshot revocation: the same supplied snapshot
  is consulted at the existing acquisition and installation
  checkpoints. No live revocation, no snapshot refresh and no
  detection of newly issued revocations is claimed.
- Internally produced evidence ONLY: the API cannot accept an
  externally supplied acquisition envelope, installation envelope,
  operation receipt, persisted handoff record or resumption
  identity — such inputs are unrepresentable by signature, which is
  exclusion by construction, not an implemented replay detector.
- Operation identity: a per-operation nonce distinguishes attempts;
  it establishes distinguishability only, never authenticity or
  enforceable replay prevention. Two independently authorized
  operations over identical content legitimately produce identical
  canonical acquisition and generation identities.
- Caller-owned acquisition staging: the coordinator never deletes,
  adopts, repairs, selects or resumes racq-* staging directories.
  Existing deterministic staging-collision refusal is preserved.
- Non-resumable handoff: the in-process operation cannot be resumed
  after process exit; supported observational installation
  reconciliation is preserved unchanged and never claims
  acquisition-staging recovery.
- Operation-owned input context: validated structured inputs are
  snapshotted BEFORE any caller-controlled transport/cancellation
  callback executes, so accidental caller-side mutation cannot
  substitute operation content mid-flight. This is accidental-
  mutation protection, not adversarial in-process resistance.
- Source audits of this module are code-review tripwires, not a
  security sandbox.

Result composition preserves foundation semantics verbatim:
  refused / failed / cancelled / uncertain / published — a physical
  rename without confirmed logical publication is never reported as
  published, and a confirmed publication is never downgraded by a
  coordinator-level reporting fault.
"""

from __future__ import annotations

import copy
import math
import secrets
from pathlib import Path

from app.domain import runtime_acquisition as ra
from app.domain import runtime_installation as ri
from app.domain import runtime_reference as rr

PHASE = "beta-3-B3.4"
COORDINATOR = "runtime_integration"
AUTHORITY_CLASS = "synthetic_acquisition"

S_PUBLISHED = "published"
S_REFUSED = "refused"
S_FAILED = "failed"
S_CANCELLED = "cancelled"
S_UNCERTAIN = "uncertain"

_NON_EXECUTABLE = {
    "production_trust": False,
    "execution_eligible": False,
    "operational_qualification": "unestablished",
    "trusted_enrollment": "unestablished",
    # PRODUCTION installation publication only — synthetic
    # publication is reported under the installation sub-envelope,
    # never folded into this declaration.
    "installation_publication": "not_performed",
    "authority_class": AUTHORITY_CLASS,
}

# Declarations required verbatim on a consumable racq:v0 sub-envelope.
_REQUIRED_ACQ_DECLS = {
    "production_trust": False,
    "execution_eligible": False,
    "operational_qualification": "unestablished",
    "trusted_enrollment": "unestablished",
    "installation_publication": "not_performed",
    "authority_class": AUTHORITY_CLASS,
}

# ---- Bounds (isolated coordinator policy) ----
_MAX_REFUSALS = 64
_MAX_REFUSAL_LEN = 160
_MAX_META_NODES = 65536          # structured input snapshot node bound
_MAX_META_DEPTH = 48             # structured input nesting bound
_MAX_META_STRING = 1 << 20       # per-string bound inside inputs
_MAX_META_BYTES = 16 * 1024 * 1024
# ^ aggregate representation budget for one structured input BEFORE
#   snapshot copying. Derived from supported shapes under WORST-CASE
#   UTF-8 expansion (4 bytes/char): selection is {component: bool}
#   over <=16 components with <=128-char keys (rref:v0 bounds) ->
#   ~10 KB. Release metadata holds <=8 releases x <=256 assets
#   (racq:v0 _MAX_RELEASES/_MAX_RELEASE_ASSETS), each asset a fixed
#   six-field record (name <=512 chars -> <=2048 B, url <=1024 chars
#   -> <=4096 B, digest ~71 B, id/size scalars) -> ~6.3 KB worst per
#   asset -> ~12.9 MB worst per full 8-release payload; 16 MiB
#   leaves ~24% headroom so every contract-valid input remains
#   accepted while still bounding the deepcopy. This is a
#   representation-usage bound for snapshot custody, NOT a process
#   RSS guarantee; char bounds and encoded-byte costs are distinct
#   accounting units (UTF-8 worst-case 4x assumed).
_MAX_REF_STRUCT_BYTES = 8 * 1024 * 1024
# ^ pre-validation representation budget for the caller reference —
#   exact-type custody must be established BEFORE the reference
#   foundation reads caller objects (validate_reference invokes
#   .get()/items()/strip() on supplied values, which would run
#   subclass hooks). Worst-case contract-valid reference under
#   worst-case UTF-8: <=2048 members x ~1.7 KB (name <=255,
#   component <=128, sha256, size) ~3.4 MB + coverage skip_names
#   <=2048 x ~1 KB ~2.1 MB + <=16 archives ~14 KB ~0.22 MB +
#   release/scalars ~1 KB -> ~5.7 MB; 8 MiB leaves ~40% headroom.
_SCALAR_COST = 32                # fixed units per scalar payload
_CONTAINER_COST = 16             # fixed units per dict/list/tuple node
_MAX_EVIDENCE_PAIRS = 64         # operation evidence fields

# Managed namespace segment inside an installation root — acquisition
# staging nested inside it, or an install root nested inside the
# operation's acquisition staging, is an ambiguous arrangement.
_INSTALL_NAMESPACE = "runtime-gens"

# Deterministic synthetic fault-injection seam (mirrors the
# foundations' precedent): a test may install hook(point, **ctx)
# invoked at fixed points ("pre_handoff", "post_installation").
# Production code never installs it; inert when None. Handoff faults
# injected this way are explicitly identified test instrumentation.
_TEST_SEAM = None
_TEST_SEAM_POINTS = frozenset({"pre_handoff", "post_installation"})


def _seam(point: str, **ctx) -> None:
    hook = _TEST_SEAM
    if hook is not None:
        hook(point, **ctx)


class _Cancelled(Exception):
    pass


def _check_cancel(cancel_check) -> None:
    """Coordinated checkpoint, mirroring foundation semantics: truthy
    return or a *Cancelled-named exception yields cancellation; other
    exceptions propagate to the coordinator boundary."""
    if cancel_check is None:
        return
    try:
        flag = cancel_check()
    except Exception as exc:
        if "ancel" in type(exc).__name__:
            raise _Cancelled() from exc
        raise
    if flag:
        raise _Cancelled()


def _env(result: dict) -> dict:
    """Every result is a bounded integration envelope — structurally
    non-executable, never a trust, enrollment, installation or
    qualification claim. Internal operation evidence only; NOT a
    public contract."""
    return {**_NON_EXECUTABLE, "coordinator": COORDINATOR,
            "phase": PHASE, **result}


def _bounded_structure(obj, max_bytes=None) -> tuple:
    """Bounded structural pre-walk of a caller-supplied structured
    input BEFORE snapshotting — counts nodes/depth/strings and the
    aggregate representation budget, and stops early rather than
    materializing or copying unbounded content.

    Returns ("ok", total_units) or ("cyclic"|"over_bound"|
    "unsupported", units_so_far).

    Supported input types are EXACT built-in JSON-shaped types:
    exact dict with exact str keys, exact list, exact tuple, exact
    str, exact bool, exact int within signed-64 range, exact finite
    float and None. Type identity is checked with `type() is` —
    subclasses of supported types are refused as unsupported BEFORE
    any caller-overridable method (len/items/iter/getitem/encode/
    conversion/copy hooks) could run on them: a node that fails the
    exact-type checks reaches the unsupported branch without ever
    being read. Exact builtins have fixed semantics — len/items/
    encode on them and the later deepcopy snapshot can invoke no
    caller-controlled hook, so the owned snapshot is always faithful
    to the validated input. Repeated references are accounted per
    occurrence (a snapshot/serialization pays them per occurrence
    too); a container re-entered on its own DFS path is a cycle and
    is rejected promptly via the active-path id set, not by
    exhausting node/depth bounds."""
    if max_bytes is None:
        max_bytes = _MAX_META_BYTES
    nodes = 0
    total = 0
    stack = [(obj, 0, True)]
    active: set[int] = set()
    while stack:
        node, depth, enter = stack.pop()
        if not enter:
            active.discard(id(node))
            continue
        nodes += 1
        if nodes > _MAX_META_NODES or depth > _MAX_META_DEPTH:
            return "over_bound", total
        # Identity-only dispatch: `type()`/is` invoke no caller code;
        # equality-based membership (e.g. `in (list, tuple)`) would run
        # a metaclass __eq__/__hash__ on custom classes and could admit
        # them as containers — admission is by exact identity ONLY.
        t = type(node)
        if t is dict:
            if id(node) in active:
                return "cyclic", total
            if len(node) > _MAX_META_NODES:
                return "over_bound", total
            active.add(id(node))
            stack.append((node, depth, False))
            total += _CONTAINER_COST
            for k, v in node.items():
                if type(k) is not str:
                    return "unsupported", total
                stack.append((k, depth + 1, True))
                stack.append((v, depth + 1, True))
        elif t is list or t is tuple:
            if id(node) in active:
                return "cyclic", total
            if len(node) > _MAX_META_NODES:
                return "over_bound", total
            active.add(id(node))
            stack.append((node, depth, False))
            total += _CONTAINER_COST
            stack.extend((v, depth + 1, True) for v in node)
        elif t is str:
            if len(node) > _MAX_META_STRING:
                return "over_bound", total
            try:
                total += len(node.encode("utf-8"))
            except UnicodeEncodeError:
                # An exact built-in str can still be unrepresentable in
                # UTF-8 (unpaired surrogates): controlled refusal, not an
                # escaping exception — and not an over-bound claim.
                return "unsupported", total
        elif node is None or t is bool:
            total += _SCALAR_COST
        elif t is int:
            if not (-(1 << 63) <= node < (1 << 63)):
                return "unsupported", total
            total += _SCALAR_COST
        elif t is float:
            if not math.isfinite(node):
                return "unsupported", total
            total += _SCALAR_COST
        else:
            return "unsupported", total
        if total > max_bytes:
            return "over_bound", total
    return "ok", total


def _staging_overlaps(racq_dir: Path, install_root: Path) -> bool:
    """Ambiguous-arrangement check: install root inside the operation's
    acquisition staging, or acquisition staging inside the managed
    installation namespace, violates ownership/isolation boundaries."""
    ir = install_root.resolve()
    rd = racq_dir.resolve()
    ns = ir / _INSTALL_NAMESPACE
    return (ir == rd or rd in ir.parents
            or ns == rd or ns in rd.parents)


def _expected_acq_dir_name(acq_id: str) -> str:
    return f"racq-{acq_id[len('racq:v0:'):][:16]}"


def integrate(ref, *, authority, selection, release_metadata,
              transport, staging_root, install_root,
              cancel_check=None) -> dict:
    """Controlled synthetic acquisition-to-installation operation.

    ref             — rref:v0-shaped reference (validated; an
                      operation-owned normalized snapshot is used
                      downstream, never a caller-mutable alias).
    authority       — required EXACT-TYPE SyntheticAcquisitionAuthority
                      instance; the identical object is held throughout.
    selection       — {component: bool} explicit per-component choice.
    release_metadata— synthetic release dict (or list); snapshotted
                      before callbacks execute.
    transport       — callable url -> iterable[bytes]; the ONLY byte
                      source (injected, never live).
    staging_root    — caller-owned isolated acquisition staging root.
    install_root    — caller-supplied isolated installation root.
    cancel_check    — optional callable consulted at the existing
                      foundation checkpoints plus one coordinator
                      handoff checkpoint.

    No parameter accepts an acquisition envelope, installation
    envelope, operation receipt, persisted handoff record or
    resumption identity — external evidence is unrepresentable.

    Returns a bounded internal integration envelope preserving the
    original racq:v0 / rgen:v0 sub-envelopes verbatim — never a
    trust, installation, enrollment or qualification claim."""
    nonce = secrets.token_hex(8)
    op: dict = {"nonce": nonce, "authority_class": AUTHORITY_CLASS}
    acq: dict | None = None

    def out(state: str, stage: str, refusals=(), acquisition=None,
            installation=None, **extra) -> dict:
        return _env({"ok": state == S_PUBLISHED, "state": state,
                     "stage": stage,
                     "refusals": [str(c)[:_MAX_REFUSAL_LEN]
                                  for c in refusals][:_MAX_REFUSALS],
                     "operation": dict(op),
                     "acquisition": acquisition,
                     "installation": installation,
                     **extra})

    try:
        # ---- I1: operation-owned input context BEFORE any caller-
        # controlled callback (transport / cancel_check) can run.
        # Exact-type custody pre-walk on the caller reference — the
        # reference foundation's normalize path invokes .get()/items()
        # /strip() on supplied objects, so subclass instances must be
        # refused here (before those reads) for the no-caller-hook and
        # owned-equals-validated guarantees to hold on the ref path.
        v = _bounded_structure(ref, _MAX_REF_STRUCT_BYTES)
        if v[0] != "ok":
            return out(S_REFUSED, "validating",
                       [f"reference_{v[0]}"])
        vres = rr.validate_reference(ref)
        if not vres["ok"]:
            return out(S_REFUSED, "validating",
                       ["reference_invalid"] + [
                           f"reference_{r[:60]}"
                           for r in vres["refusals"][:4]])
        ref_owned = vres["reference"]  # normalized, operation-owned
        ref_digest = rr.reference_digest(ref_owned)
        if len(op) > _MAX_EVIDENCE_PAIRS:
            return out(S_REFUSED, "validating",
                       ["operation_evidence_over_bound"])
        op["reference_digest"] = ref_digest
        op["runtime_key"] = ref_owned["runtime_key"]
        op["flavor"] = ref_owned["flavor"]

        # Exact-type authority: subclasses and lookalikes refuse.
        if authority is None:
            return out(S_REFUSED, "validating",
                       ["authority_context_absent"])
        if type(authority) is not ra.SyntheticAcquisitionAuthority:
            op["authority"] = "subclass" if isinstance(
                authority, ra.SyntheticAcquisitionAuthority) \
                else "unsupported"
            return out(S_REFUSED, "validating",
                       ["authority_context_invalid"])
        # Supplied-snapshot revocation disposition (evidence only —
        # absence is not approval; enforcement stays inside the
        # foundation checkpoints).
        op["revocation"] = "revoked" if authority.is_revoked(
            ref_digest) else "absent"

        if not callable(transport):
            return out(S_REFUSED, "validating",
                       ["transport_not_callable"])
        if staging_root is None:
            return out(S_REFUSED, "validating",
                       ["staging_root_absent"])
        if install_root is None:
            return out(S_REFUSED, "validating",
                       ["install_root_absent"])
        try:
            # Pinned at entry WITHOUT symlink resolution: absolute()
            # anchors relative paths against the entry-time working
            # directory while the foundations' own reparse checks
            # still see the originally supplied path chain.
            sr = Path(staging_root).absolute()
            ir = Path(install_root).absolute()
        except (OSError, TypeError, ValueError):
            return out(S_REFUSED, "validating", ["root_path_invalid"])

        # Bounded operation-owned snapshots of mutable structured
        # inputs — aliases to caller-owned containers are never held.
        if isinstance(selection, dict):
            v = _bounded_structure(selection)
            if v[0] != "ok":
                return out(S_REFUSED, "validating",
                           [f"selection_{v[0]}"])
            try:
                sel_owned = copy.deepcopy(selection)
            except Exception:  # noqa: BLE001 — fail closed rather
                # than aliasing an un-copyable structured input
                return out(S_REFUSED, "validating",
                           ["selection_uncopyable"])
        else:
            sel_owned = selection  # acquire() refuses non-mappings
        v = _bounded_structure(release_metadata)
        if v[0] != "ok":
            return out(S_REFUSED, "validating",
                       [f"release_metadata_{v[0]}"])
        try:
            meta_owned = copy.deepcopy(release_metadata)
        except Exception:  # noqa: BLE001 — fail closed on
            # un-copyable structured input rather than aliasing it
            return out(S_REFUSED, "validating",
                       ["release_metadata_uncopyable"])

        comps = {a["component"] for a in ref_owned["archives"]}

        # Ambiguous root arrangements determinable BEFORE acquisition:
        # the operation's acquisition staging dir name is a pure
        # function of the already-owned normalized context, so an
        # overlap can be refused here — before any transport callback
        # or managed write — instead of only at handoff.
        if isinstance(sel_owned, dict):
            early_selected = sorted(c for c in comps
                                    if sel_owned.get(c) is True)
            try:
                early_res, early_rf = ra.resolve_assets(
                    ref_owned, early_selected, meta_owned)
            except Exception:  # noqa: BLE001 — the genuine
                # acquisition performs the authoritative resolution
                early_res, early_rf = None, ["resolver_fault"]
            if early_res is not None and not early_rf:
                early_assets = {
                    c: {"asset_id": r["asset_id"], "name": r["name"],
                        "size": r["size"], "sha256": r["sha256"],
                        "source": r["source"]}
                    for c, r in sorted(early_res.items())}
                early_id = ra.acquisition_digest(
                    {"contract": ra.RACQ_VERSION,
                     "reference_digest": ref_digest,
                     "runtime_key": ref_owned["runtime_key"],
                     "flavor": ref_owned["flavor"],
                     "selected": early_selected,
                     "omitted": sorted(c for c in comps
                                       if sel_owned.get(c)
                                       is not True),
                     "assets": early_assets})
                if _staging_overlaps(
                        sr / _expected_acq_dir_name(early_id), ir):
                    return out(S_REFUSED, "validating",
                               ["staging_install_overlap"])

        # ---- I2: genuine acquisition invocation — the validated
        # operation-owned normalized reference, never the caller's
        # mutable input alias (the same ref_owned context feeds
        # identity, resolution, permit reconstruction, the same-
        # context requery, handoff validation and installation).
        try:
            acq = ra.acquire(ref_owned, authority=authority,
                             selection=sel_owned,
                             release_metadata=meta_owned,
                             transport=transport,
                             staging_root=sr,
                             cancel_check=cancel_check)
        except _Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 — coordinator
            # boundary: an escaping foundation fault is a controlled
            # failure, never an upgraded result
            return out(S_FAILED, "acquisition",
                       [f"coordinator_boundary:{type(exc).__name__}"],
                       failure={"class": "coordinator",
                                "code": type(exc).__name__})
        if not isinstance(acq, dict) \
                or acq.get("state") != ra.S_COMPLETED \
                or acq.get("ok") is not True:
            st = acq.get("state") if isinstance(acq, dict) else None
            if st == ra.S_CANCELLED:
                return out(S_CANCELLED, "acquisition",
                           acquisition=acq)
            if st == ra.S_FAILED:
                return out(S_FAILED, "acquisition",
                           acquisition=acq)
            return out(S_REFUSED, "acquisition", acquisition=acq)
        acq_id = acq.get("acquisition")
        op["acquisition"] = acq_id

        # ---- I3: controlled handoff — verify canonical association
        # on internally produced evidence only, then exact same-
        # context permit requery before any installation write. The
        # CLAIMED envelope identity is re-read here: it must equal
        # both the produced digest and the recomputed canonical one.
        _seam("pre_handoff", operation=op, acquisition=acq)
        env_id = acq.get("acquisition")
        href = []

        if acq.get("contract") != ra.RACQ_VERSION:
            href.append("acquisition_contract_invalid")
        for k, v in _REQUIRED_ACQ_DECLS.items():
            if acq.get(k) != v:
                href.append(f"acquisition_declaration_altered:{k}")
        if not isinstance(env_id, str) \
                or not env_id.startswith("racq:v0:") \
                or len(env_id) != len("racq:v0:") + 64:
            href.append("acquisition_identity_invalid")
        elif env_id != acq_id:
            href.append("acquisition_identity_mismatch")
        aref = acq.get("reference") or {}
        if aref.get("digest") != ref_digest:
            href.append("acquisition_reference_digest_mismatch")
        if aref.get("runtime_key") != ref_owned["runtime_key"] \
                or aref.get("flavor") != ref_owned["flavor"]:
            href.append("acquisition_component_key_mismatch")
        if aref.get("validation_ok") is not True:
            href.append("acquisition_reference_unvalidated")

        # Operation-owned selection partition (acquire() already
        # enforced exactness on the owned snapshot).
        if isinstance(sel_owned, dict):
            selected = sorted(c for c in comps
                              if sel_owned.get(c) is True)
            omitted = sorted(c for c in comps
                             if sel_owned.get(c) is False)
        else:
            selected, omitted = [], []  # unreachable post-completion
        op["selected"], op["omitted"] = selected, omitted
        acomps = acq.get("components") or {}
        if acomps.get("selected") != selected \
                or acomps.get("omitted") != omitted:
            href.append("acquisition_selection_inconsistent")

        # Independent canonical acquisition identity recomputation
        # via the public resolver + digest interfaces.
        resolutions, rrefusals = ra.resolve_assets(
            ref_owned, selected, meta_owned)
        if rrefusals:
            href.append("handoff_assets_unresolvable")
            assets_plan = None
        else:
            assets_plan = {c: {"asset_id": r["asset_id"],
                               "name": r["name"],
                               "size": r["size"],
                               "sha256": r["sha256"],
                               "source": r["source"]}
                           for c, r in sorted(resolutions.items())}
            identity = {"contract": ra.RACQ_VERSION,
                        "reference_digest": ref_digest,
                        "runtime_key": ref_owned["runtime_key"],
                        "flavor": ref_owned["flavor"],
                        "selected": selected, "omitted": omitted,
                        "assets": assets_plan}
            if ra.acquisition_digest(identity) != env_id:
                href.append("acquisition_identity_mismatch")

        aauth = acq.get("authority") or {}
        if aauth.get("association") != "established" \
                or aauth.get("class") != AUTHORITY_CLASS:
            href.append("acquisition_authority_not_established")
        if aauth.get("extract_permitted") is not True:
            href.append("acquisition_extract_not_permitted")

        stag = acq.get("staging") or {}
        sdir_name = stag.get("dir")
        if not isinstance(sdir_name, str) \
                or not isinstance(env_id, str) \
                or sdir_name != _expected_acq_dir_name(env_id) \
                or stag.get("complete") is not True:
            href.append("acquisition_staging_inconsistent")
            racq_dir = None
        else:
            racq_dir = sr / sdir_name
            if not racq_dir.is_dir() \
                    or not (racq_dir / "members").is_dir():
                href.append("acquisition_staging_missing")
        op["staging_dir"] = sdir_name

        # IR4 — exact same-context permit requery through public
        # interfaces only: repeated authorization check against the
        # SAME supplied synthetic context, never an independently
        # authenticated reauthorization.
        op["permit_recheck"] = "not_performed"
        if assets_plan is not None:
            rel = ref_owned["release"]
            permit = {"reference_digest": ref_digest,
                      "runtime_key": ref_owned["runtime_key"],
                      "flavor": ref_owned["flavor"],
                      "components": selected,
                      "release_id": rel["release_id"],
                      "tag": rel["tag"],
                      "assets": assets_plan,
                      "permitted_ops": [ra.OP_ACQUIRE, ra.OP_EXTRACT]}
            if authority.permits(permit):
                op["permit_recheck"] = "match"
            elif authority.permits(
                    dict(permit, permitted_ops=[ra.OP_ACQUIRE])):
                # A completed acquisition implies the full
                # acquire+extract permit matched at acquire time —
                # an acquire-only requery is an inconsistency, not a
                # partial authorization.
                op["permit_recheck"] = "acquire_only"
                href.append("permit_requery_inconsistent")
            else:
                op["permit_recheck"] = "unmatched"
                href.append("permit_requery_unmatched")

        if racq_dir is not None and _staging_overlaps(racq_dir, ir):
            href.append("staging_install_overlap")

        if href:
            return out(S_REFUSED, "handoff", href, acquisition=acq)

        # Handoff cancellation checkpoint — distinguishes "cancelled
        # after acquisition, before installation" (installation is
        # never invoked) from an installation-stage cancellation.
        _check_cancel(cancel_check)

        # ---- I4: genuine installation invocation — the identical
        # supplied authority instance, the operation-owned reference
        # and the observed acquisition staging association.
        try:
            inst = ri.install(ref_owned, acq, authority=authority,
                              source_root=sr, install_root=ir,
                              cancel_check=cancel_check)
        except _Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 — an escaping
            # foundation fault is controlled failure evidence; the
            # install implementation itself handles post-commit
            # exceptions internally (uncertain, never concealed)
            return out(S_FAILED, "installation",
                       [f"coordinator_boundary:{type(exc).__name__}"],
                       acquisition=acq,
                       failure={"class": "coordinator",
                                "code": type(exc).__name__})
        if not isinstance(inst, dict):
            return out(S_FAILED, "installation",
                       ["installation_result_invalid"],
                       acquisition=acq)

        # ---- I5: accurate disposition composition. The installation
        # result is captured BEFORE any fallible post-installation
        # composition; a coordinator-level fault after a confirmed
        # publication must never downgrade it (IR5).
        istate = inst.get("state")
        try:
            _seam("post_installation", operation=op,
                  acquisition=acq, installation=inst)
            pub = inst.get("publication") or {}
            extra = {"synthetic_publication": inst.get(
                         "synthetic_publication",
                         pub.get("state", "not_performed"))}
            if inst.get("generation") is not None:
                extra["generation"] = inst["generation"]
            if istate == S_UNCERTAIN:
                extra["reconciliation_required"] = True
                if inst.get("uncertain_cause") is not None:
                    extra["uncertain_cause"] = inst["uncertain_cause"]
            if inst.get("failure") is not None:
                extra["failure"] = inst["failure"]
            if inst.get("idempotent"):
                extra["idempotent"] = True
            return out(istate if istate in
                       (S_PUBLISHED, S_REFUSED, S_FAILED,
                        S_CANCELLED, S_UNCERTAIN) else S_FAILED,
                       "installation",
                       inst.get("refusals", []),
                       acquisition=acq, installation=inst, **extra)
        except Exception as exc:  # noqa: BLE001 — IR5: preserve the
            # ACTUAL installation result; never downgrade a confirmed
            # publication to failure/cancellation and never fabricate
            # publication evidence
            return _env({"ok": istate == S_PUBLISHED,
                         "state": istate if isinstance(
                             istate, str) else S_UNCERTAIN,
                         "stage": "installation",
                         "refusals": [],
                         "composition_fault": type(exc).__name__,
                         "operation": dict(op),
                         "acquisition": acq,
                         "installation": inst,
                         "synthetic_publication": inst.get(
                             "synthetic_publication"),
                         "reconciliation_required":
                             istate == S_UNCERTAIN})
    except _Cancelled:
        # Coordinator-level cancellation checkpoint (post-acquisition
        # handoff): the original acquisition evidence is preserved and
        # installation is never invoked.
        return out(S_CANCELLED, "handoff", ["cancelled"],
                   acquisition=acq)


__all__ = [
    "AUTHORITY_CLASS",
    "COORDINATOR",
    "PHASE",
    "S_CANCELLED",
    "S_FAILED",
    "S_PUBLISHED",
    "S_REFUSED",
    "S_UNCERTAIN",
    "integrate",
]
