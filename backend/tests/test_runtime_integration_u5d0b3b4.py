"""U-5d-0b Phase beta-3-B3.4 — controlled synthetic acquisition-to-
installation integration coordinator tests.

Every integrated operation runs only against synthetic references,
synthetic in-memory ZIP archives, an injected chunk-transport and
isolated pytest tmp_path staging/installation roots. Nothing here
contacts a network, reads a production runtime/model directory,
enrolls a reference, executes anything or activates production
behavior. Explicitly identified fault injection uses only the
deterministic _TEST_SEAM hooks — never a mock of the foundations.
"""

from __future__ import annotations

import ast
import copy
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.domain import runtime_acquisition as ra
from app.domain import runtime_installation as rti
from app.domain import runtime_integration as rint
from app.domain import runtime_reference as rr
from tests.test_runtime_acquisition_u5d0b3b2 import (
    _ACQ_CONSUMERS,
    _acq_mention_hits,
    _auth,
    _multi,
    _permit,
    _sel,
    _single,
    _transport,
)
from tests.test_runtime_installation_u5d0b3b3 import _fake_acq
from tests.test_runtime_installation_u5d0b3b3 import _single as _inst_single

EXPECTED_DECLS = {
    "production_trust": False,
    "execution_eligible": False,
    "operational_qualification": "unestablished",
    "trusted_enrollment": "unestablished",
    "installation_publication": "not_performed",
}

# Backend-relative paths authorized to mention the integration
# coordinator — exact identities, never substring exemptions.
_COORD_CONSUMERS = frozenset({
    "app/domain/runtime_integration.py",
    "tests/test_runtime_integration_u5d0b3b4.py",
    # the a87 registry names the authorized coordinator path
    "tests/test_runtime_acquisition_u5d0b3b2.py",
})


def _decls(res):
    return {k: res[k] for k in EXPECTED_DECLS}


def _integrate(scn, tmp_path, authority=None, selection=None, meta=None,
               transport=None, staging_root=None, install_root=None,
               cancel_check=None, ref=None):
    sel = selection if selection is not None else _sel(scn)
    known = {a["component"] for a in scn["ref"]["archives"]}
    auth = authority if authority is not None else _auth(
        scn, sorted(c for c in known
                    if isinstance(sel, dict) and sel.get(c) is True))
    return rint.integrate(
        ref if ref is not None else scn["ref"], authority=auth,
        selection=sel,
        release_metadata=meta if meta is not None else scn["meta"],
        transport=transport if transport is not None
        else _transport(scn),
        staging_root=staging_root if staging_root is not None
        else tmp_path / "staging",
        install_root=install_root if install_root is not None
        else tmp_path / "gens",
        cancel_check=cancel_check)


@pytest.fixture(autouse=True)
def _reset():
    rint._TEST_SEAM = None
    rti._TEST_SEAM = None
    yield
    rint._TEST_SEAM = None
    rti._TEST_SEAM = None
    rti.reset_locks()


def _seam_on(module, *points, fn):
    def seam(point, **kw):
        if point in points:
            fn(point=point, **kw)
    return seam


# ----------------------------------------------------------- H3 audit
# Coordinator source allowlist — EXACT module and symbol associations.
# `import` statements may only name these full module paths:
_COORD_IMPORT_MODULES = frozenset({"copy", "math", "secrets"})
# `from ... import ...` statements may only use these modules, and
# every imported symbol must appear in the module's permitted set:
_COORD_FROM_IMPORTS = {
    "__future__": frozenset({"annotations"}),
    "pathlib": frozenset({"Path"}),
    # permitted domain dependencies — default-deny all other
    # app.domain modules (runtime_integrity is not needed and is not
    # permitted)
    "app.domain": frozenset({"runtime_acquisition",
                             "runtime_installation",
                             "runtime_reference"}),
}
# Banned identifier/dependency surface in the coordinator production
# source — preserved verbatim from the original inline audit.
_COORD_BANNED_TOKENS = (
    "socket", "urllib", "requests", "httpx",
    "subprocess", "os.system", "Popen", "os.exec",
    "importlib", "__import__", "eval", "exec",
    "RuntimeInstall", "runtime_installs", "Session",
    "runtimes_root", "model_files", "install_runtime_zip",
    "sqlalchemy", "alembic", "shutil", ".unlink",
    "rmtree", "os.remove", "os.rmdir",
    "ReferenceRegistry", "approve", "activate",
    "enqueue", "job")


def _audit_coordinator_source(src: str) -> list:
    """Independently testable coordinator production-source audit —
    returns a list of violation strings (empty = clean). Handles
    `import`, `from ... import ...` (exact module AND symbol),
    aliases, dotted names, relative imports, wildcards, async
    surface and dynamic-import mechanisms; then applies the banned
    token scan. A regression tripwire, NOT a security sandbox."""
    import re
    violations = []
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, (ast.AsyncFunctionDef, ast.AsyncFor,
                             ast.AsyncWith, ast.Await)):
            violations.append(
                f"async_surface:{type(node).__name__}")
        elif isinstance(node, ast.Import):
            for a in node.names:
                # dotted names must match the allowlist EXACTLY —
                # root-prefix permission would admit e.g. os.path
                if a.name not in _COORD_IMPORT_MODULES:
                    violations.append(f"unauthorized_import:{a.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                violations.append(
                    f"relative_import:level{node.level}:{node.module}")
                continue
            if node.module not in _COORD_FROM_IMPORTS:
                violations.append(f"unauthorized_from:{node.module}")
                continue
            for a in node.names:
                if a.name == "*":
                    violations.append(
                        f"wildcard_import:{node.module}")
                elif a.name not in _COORD_FROM_IMPORTS[node.module]:
                    violations.append(
                        f"unauthorized_symbol:{node.module}.{a.name}")
        elif isinstance(node, ast.Name) and node.id in (
                "__import__", "eval", "exec"):
            violations.append(f"dynamic_import:{node.id}")
    for banned in _COORD_BANNED_TOKENS:
        pat = (r"\b" if banned[0].isalnum() or banned[0] == "_"
               else "") + re.escape(banned) + r"\b"
        if re.search(pat, src) is not None:
            violations.append(f"banned_token:{banned}")
    return violations


def _bounded_wait(cond, timeout: float) -> bool:
    """Condition-driven bounded wait — polls the condition until it
    holds or the deadline expires (synchronization mechanism is the
    condition itself; the poll interval is not a correctness
    dependency)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


# =============================================================== group A
# genuine integrated success


def test_i01_genuine_integrated_success(tmp_path):
    """Real acquire + real install through the coordinator."""
    scn = _single()
    res = _integrate(scn, tmp_path)
    assert res["ok"] is True
    assert res["state"] == "published"
    assert res["stage"] == "installation"
    assert res["refusals"] == []
    acq, inst = res["acquisition"], res["installation"]
    assert acq["state"] == "completed" and acq["ok"] is True
    assert inst["state"] == "published"
    assert inst["publication"]["state"] == "committed"
    assert res["synthetic_publication"] == "committed"
    gen = tmp_path / "gens" / "runtime-gens" / "sdcpp" / "cuda" \
        / ".generations" / inst["generation"]["id"]
    assert gen.is_dir()
    assert (gen / "members" / "sd.exe").read_bytes() == b"sd-bytes"
    op = res["operation"]
    assert op["acquisition"] == acq["acquisition"]
    assert op["reference_digest"] == rr.reference_digest(scn["ref"])
    assert op["permit_recheck"] == "match"
    assert op["revocation"] == "absent"
    assert op["staging_dir"] == acq["staging"]["dir"]
    assert _decls(res) == EXPECTED_DECLS


def test_i02_sub_envelopes_verbatim_and_operation_identity(tmp_path):
    scn = _single()
    res = _integrate(scn, tmp_path)
    assert res["acquisition"]["contract"] == "racq:v0"
    assert res["installation"]["contract"] == "rgen:v0"
    assert res["coordinator"] == "runtime_integration"
    assert res["phase"] == "beta-3-B3.4"
    op = res["operation"]
    assert isinstance(op["nonce"], str) and len(op["nonce"]) == 16
    assert op["authority_class"] == "synthetic_acquisition"
    assert op["selected"] == ["runtime"] and op["omitted"] == []


def test_i03_multi_component_integrated(tmp_path):
    scn = _multi()
    res = _integrate(scn, tmp_path)
    assert res["ok"], res["refusals"]
    assert res["operation"]["selected"] == ["cudart", "opt", "runtime"]
    members = {m["name"] for m in res["installation"]["members"]}
    assert {"sd.exe", "sd.dll", "cudart.dll", "opt.txt"} <= members


# =============================================================== group B
# authority, permit and revocation behavior


def test_i10_subclass_authority_refused():
    class _Sub(ra.SyntheticAcquisitionAuthority):
        pass
    scn = _single()
    sel = _sel(scn)
    auth = _Sub([_permit(scn, list(sel))])
    res = rint.integrate(scn["ref"], authority=auth, selection=sel,
                         release_metadata=scn["meta"],
                         transport=_transport(scn),
                         staging_root="x", install_root="y")
    assert res["state"] == "refused" and res["stage"] == "validating"
    assert res["refusals"] == ["authority_context_invalid"]
    assert res["operation"]["authority"] == "subclass"


def test_i11_unsupported_authority_refused(tmp_path):
    scn = _single()
    res = _integrate(scn, tmp_path, authority=object())
    assert res["refusals"] == ["authority_context_invalid"]
    assert res["operation"]["authority"] == "unsupported"


def test_i12_absent_authority_refused(tmp_path):
    scn = _single()
    res = _integrate(scn, tmp_path, authority=None)
    res = rint.integrate(scn["ref"], authority=None, selection=_sel(scn),
                         release_metadata=scn["meta"],
                         transport=_transport(scn),
                         staging_root=tmp_path, install_root=tmp_path)
    assert res["refusals"] == ["authority_context_absent"]


def test_i13_revoked_snapshot_refused_before_transport_and_install(
        tmp_path):
    """IR2: a reference already revoked in the supplied immutable
    snapshot is refused by ACQUISITION — transport and installation
    are never invoked."""
    scn = _single()
    sel = _sel(scn)
    auth = _auth(scn, list(sel),
                 revoked=[rr.reference_digest(scn["ref"])])
    calls = []

    def transport(url):
        calls.append(url)
        return iter([scn["urls"][url]])
    res = _integrate(scn, tmp_path, authority=auth, transport=transport)
    assert res["state"] == "refused" and res["stage"] == "acquisition"
    assert "authority_revoked" in res["acquisition"]["refusals"]
    assert calls == []                       # transport never invoked
    assert res["installation"] is None       # install never invoked
    assert res["operation"]["revocation"] == "revoked"


def test_i14_missing_acquire_permission_refused(tmp_path):
    """Missing ACQUISITION permission (permit grants extract only):
    no completed acquisition is produced and installation is never
    invoked."""
    scn = _single()
    sel = _sel(scn)
    auth = _auth(scn, list(sel), ops=("extract",))
    res = _integrate(scn, tmp_path, authority=auth)
    assert res["state"] == "refused" and res["stage"] == "acquisition"
    assert "authority_association_unmatched" in \
        res["acquisition"]["refusals"]
    assert res["installation"] is None


def test_i15_missing_extract_permission_no_completed_acq(tmp_path):
    """IR2: an acquire-only permit cannot authorize extraction — no
    completed acquisition becomes eligible for handoff."""
    scn = _single()
    sel = _sel(scn)
    auth = _auth(scn, list(sel), ops=("acquire",))
    res = _integrate(scn, tmp_path, authority=auth)
    assert res["state"] == "refused" and res["stage"] == "acquisition"
    assert any(r.startswith("operation_not_permitted:extract")
               for r in res["acquisition"]["refusals"])
    assert res["installation"] is None


def test_i16_permit_requery_agrees_with_acquire_time(tmp_path,
                                                    monkeypatch):
    """IR4: explicit instrumentation — record every permits() query;
    the coordinator's handoff requery must be the identical canonical
    permit the acquisition authorized with."""
    scn = _single()
    sel = _sel(scn)
    seen = []
    orig = ra.SyntheticAcquisitionAuthority.permits

    def recording(self, permit):
        seen.append(dict(permit))
        return orig(self, permit)
    monkeypatch.setattr(ra.SyntheticAcquisitionAuthority, "permits",
                        recording)
    res = _integrate(scn, tmp_path, authority=_auth(scn, list(sel)))
    assert res["ok"], res["refusals"]
    assert res["operation"]["permit_recheck"] == "match"
    # acquire queried full ops; coordinator requery = same canonical
    # permit contents (reference digest, components, release, assets,
    # permitted ops) against the same supplied authority instance.
    full = [p for p in seen if p["permitted_ops"] == ["acquire",
                                                    "extract"]]
    assert len(full) == 2                    # acquire-time + requery
    assert full[0] == full[1]
    assert full[1]["reference_digest"] == \
        rr.reference_digest(scn["ref"])
    assert full[1]["components"] == ["runtime"]
    assert full[1]["release_id"] == 1 and full[1]["tag"] == "v1"
    a = full[1]["assets"]["runtime"]
    for k in ("asset_id", "name", "size", "sha256", "source"):
        assert a[k] is not None
    monkeypatch.undo()


def test_i17_injected_handoff_permit_corruption_refused(tmp_path):
    """Explicit FAULT INJECTION: the pre_handoff seam corrupts the
    recomputed permit association evidence — the coordinator must
    refuse rather than proceed on inconsistent handoff evidence."""
    scn = _single()

    def corrupt(point, operation, acquisition):
        # fault injection: fabricate a divergent staged-association
        # claim the coordinator's checks must catch
        acquisition["staging"]["dir"] = "racq-forged"
    rint._TEST_SEAM = _seam_on(rint, "pre_handoff", fn=corrupt)
    res = _integrate(scn, tmp_path)
    assert res["state"] == "refused" and res["stage"] == "handoff"
    assert "acquisition_staging_inconsistent" in res["refusals"]
    assert res["installation"] is None


def test_i18_injected_identity_corruption_refused(tmp_path):
    """Explicit FAULT INJECTION: forged acquisition digest is caught
    by canonical identity recomputation."""
    scn = _single()

    def corrupt(point, operation, acquisition):
        acquisition["acquisition"] = "racq:v0:" + "0" * 64
    rint._TEST_SEAM = _seam_on(rint, "pre_handoff", fn=corrupt)
    res = _integrate(scn, tmp_path)
    assert res["state"] == "refused" and res["stage"] == "handoff"
    assert ("acquisition_identity_invalid" in res["refusals"]
            or "acquisition_identity_mismatch" in res["refusals"])


def test_i19_different_authority_identical_content(tmp_path):
    """Two distinct valid authorities authorizing identical content:
    canonical acquisition digest is IDENTICAL — distinguishability
    is operation context, never digest mismatch."""
    scn = _single()
    sel = _sel(scn)
    a1 = _auth(scn, list(sel))
    a2 = _auth(scn, list(sel))
    r1 = _integrate(scn, tmp_path, authority=a1,
                    staging_root=tmp_path / "s1")
    r2 = _integrate(scn, tmp_path, authority=a2,
                    staging_root=tmp_path / "s2")
    assert r1["ok"] and r2["ok"]
    assert r1["operation"]["acquisition"] == \
        r2["operation"]["acquisition"]
    assert r1["operation"]["nonce"] != r2["operation"]["nonce"]
    assert r2["installation"]["synthetic_publication"] == \
        "already_committed"


# =============================================================== group C
# operation-owned input custody (IR3)


def test_i20_reference_mutation_during_transport(tmp_path):
    """Caller mutates the ref dict mid-operation (inside its own
    transport callback): the operation completes on the unchanged
    operation-owned context."""
    scn = _single()
    import copy
    ref = copy.deepcopy(scn["ref"])       # caller's own dict
    expected_digest = rr.reference_digest(ref)
    real = _transport(scn)

    def transport(url):
        ref["flavor"] = "mutated"          # caller-side mutation
        ref["archives"].clear()
        return real(url)
    res = _integrate(scn, tmp_path, ref=ref, transport=transport)
    assert res["ok"], res["refusals"]
    assert res["operation"]["reference_digest"] == expected_digest


def test_i21_selection_mutation_during_transport(tmp_path):
    scn = _single()
    sel = _sel(scn)
    real = _transport(scn)

    def transport(url):
        sel["runtime"] = False             # caller-side mutation
        return real(url)
    res = _integrate(scn, tmp_path, selection=sel,
                     transport=transport)
    assert res["ok"], res["refusals"]
    assert res["operation"]["selected"] == ["runtime"]


def test_i22_release_metadata_mutation_during_transport(tmp_path):
    scn = _single()
    meta = scn["meta"]
    real = _transport(scn)

    def transport(url):
        meta["assets"].clear()             # caller-side mutation
        meta["tag_name"] = "mutated"
        return real(url)
    res = _integrate(scn, tmp_path, meta=meta, transport=transport)
    assert res["ok"], res["refusals"]


def test_i23_mutation_during_cancellation_callback(tmp_path):
    """A cancel_check that mutates caller inputs and declines: the
    operation still completes on the owned context."""
    scn = _single()
    sel = _sel(scn)
    meta = scn["meta"]

    def cancel_check():
        sel.clear()
        meta.clear()
        return False
    res = _integrate(scn, tmp_path, selection=sel, meta=meta,
                     cancel_check=cancel_check)
    assert res["ok"], res["refusals"]


def test_i24_relative_root_paths_stable(tmp_path, monkeypatch):
    """Relative staging/install roots resolve against the entry-time
    working directory and succeed."""
    scn = _single()
    monkeypatch.chdir(tmp_path)
    res = _integrate(scn, tmp_path,
                     staging_root=Path("rel-staging"),
                     install_root="rel-gens")
    assert res["ok"], res["refusals"]
    assert (tmp_path / "rel-staging"
            / res["acquisition"]["staging"]["dir"]).is_dir()


def test_i25_over_bound_structured_input_refused(tmp_path):
    scn = _single()
    big = {"release_id": 1, "tag_name": "v1",
           "assets": [{"id": i, "name": f"a{i}.zip", "size": 1,
                       "browser_download_url": "https://x/a",
                       "digest": "sha256:" + "0" * 64}
                      for i in range(70000)]}
    res = _integrate(scn, tmp_path, meta=big)
    assert res["state"] == "refused" and res["stage"] == "validating"
    assert res["refusals"] == ["release_metadata_over_bound"]
    assert res["acquisition"] is None


def test_i26_staging_inside_install_namespace_refused(tmp_path):
    """Ambiguous arrangement: the operation's acquisition staging
    would sit inside the managed installation namespace."""
    scn = _single()
    ref_d = rr.reference_digest(scn["ref"])
    resolutions, rref = ra.resolve_assets(
        rr.validate_reference(scn["ref"])["reference"], ["runtime"],
        scn["meta"])
    assert not rref
    assets = {c: {"asset_id": r["asset_id"], "name": r["name"],
                  "size": r["size"], "sha256": r["sha256"],
                  "source": r["source"]}
              for c, r in sorted(resolutions.items())}
    acq_id = ra.acquisition_digest(
        {"contract": "racq:v0", "reference_digest": ref_d,
         "runtime_key": "sdcpp", "flavor": "cuda",
         "selected": ["runtime"], "omitted": [], "assets": assets})
    # staging_root inside <install_root>/runtime-gens — determinable
    # BEFORE acquisition: refused at validation, before any managed
    # write (H5 strengthened: no transport, no racq-* dir at all)
    ir = tmp_path / "gens"
    slot = ir / "runtime-gens" / "slot"
    slot.mkdir(parents=True)
    (slot / "keep.me").write_bytes(b"caller-content")
    res = _integrate(scn, tmp_path, staging_root=slot, install_root=ir)
    assert res["state"] == "refused"
    assert res["stage"] == "validating"
    assert res["refusals"] == ["staging_install_overlap"]
    assert res["acquisition"] is None
    assert res["installation"] is None
    # no managed writes occurred for the refused arrangement, and the
    # caller's pre-existing content is untouched (never deleted)
    assert not (slot / f"racq-{acq_id[8:][:16]}").exists()
    assert (slot / "keep.me").read_bytes() == b"caller-content"


def test_i27_install_root_inside_acq_staging_refused(tmp_path):
    """Ambiguous arrangement: install root nested inside the
    operation's acquisition staging directory."""
    scn = _single()
    ref_d = rr.reference_digest(scn["ref"])
    resolutions, _ = ra.resolve_assets(
        rr.validate_reference(scn["ref"])["reference"], ["runtime"],
        scn["meta"])
    assets = {c: {"asset_id": r["asset_id"], "name": r["name"],
                  "size": r["size"], "sha256": r["sha256"],
                  "source": r["source"]}
              for c, r in sorted(resolutions.items())}
    acq_id = ra.acquisition_digest(
        {"contract": "racq:v0", "reference_digest": ref_d,
         "runtime_key": "sdcpp", "flavor": "cuda",
         "selected": ["runtime"], "omitted": [], "assets": assets})
    sr = tmp_path / "staging"
    res = _integrate(scn, tmp_path, staging_root=sr,
                     install_root=sr / f"racq-{acq_id[8:][:16]}"
                     / "nested-gens")
    assert res["state"] == "refused"
    # determinable before acquisition: validating-stage refusal, no
    # managed writes (H5 strengthened)
    assert res["stage"] == "validating"
    assert res["refusals"] == ["staging_install_overlap"]
    assert res["acquisition"] is None
    assert res["installation"] is None
    assert not sr.exists()


# =============================================================== group D
# acquisition and handoff failure composition


def test_i30_acquisition_refusal_propagates(tmp_path):
    scn = _single()
    res = _integrate(scn, tmp_path,
                     selection={"runtime": True, "ghost": True})
    assert res["state"] == "refused" and res["stage"] == "acquisition"
    assert res["installation"] is None
    assert res["acquisition"]["state"] == "refused"


def test_i31_acquisition_failure_propagates(tmp_path):
    scn = _single()

    def bad_transport(url):
        raise OSError("synthetic transport fault")
    res = _integrate(scn, tmp_path, transport=bad_transport)
    assert res["state"] == "failed" and res["stage"] == "acquisition"
    assert res["acquisition"]["state"] == "failed"
    assert res["installation"] is None


def test_i32_acquisition_cancellation_propagates(tmp_path):
    scn = _single()
    res = _integrate(scn, tmp_path, cancel_check=lambda: True)
    assert res["state"] == "cancelled" and res["stage"] == "acquisition"
    assert res["acquisition"]["state"] == "cancelled"
    assert res["installation"] is None


def test_i33_cancel_after_acquisition_before_installation(tmp_path):
    """Cancellation requested once acquisition has completed but
    before installation: install is never invoked, acquisition
    staging remains caller-owned."""
    scn = _single()
    sel = _sel(scn)
    # Learn the acquisition's exact cancel-checkpoint count with a
    # genuine probe acquisition — the integrated cancel then fires on
    # the FIRST post-acquisition consult (the handoff checkpoint).
    probe_n = [0]

    def probe_cc():
        probe_n[0] += 1
        return False
    probe = ra.acquire(scn["ref"], authority=_auth(scn, ["runtime"]),
                       selection=sel, release_metadata=scn["meta"],
                       transport=_transport(scn),
                       staging_root=tmp_path / "probe",
                       cancel_check=probe_cc)
    assert probe["state"] == "completed", probe["refusals"]
    m = [0]

    def cancel_check():
        m[0] += 1
        return m[0] > probe_n[0]
    res = _integrate(scn, tmp_path, cancel_check=cancel_check)
    assert res["state"] == "cancelled" and res["stage"] == "handoff"
    assert res["acquisition"]["state"] == "completed"
    assert res["installation"] is None
    assert (tmp_path / "staging"
            / res["acquisition"]["staging"]["dir"]).is_dir()


def test_i34_staged_member_corruption_refused_by_install(tmp_path):
    """A staged member corrupted between acquisition and installation
    is caught by the independent installation verification."""
    scn = _single()

    def corrupt(point, operation, acquisition):
        mdir = (tmp_path / "staging" / acquisition["staging"]["dir"]
                / "members")
        for f in mdir.iterdir():
            f.write_bytes(b"CORRUPTD")     # same length — sha mismatch
    rint._TEST_SEAM = _seam_on(rint, "pre_handoff", fn=corrupt)
    res = _integrate(scn, tmp_path)
    assert res["state"] == "refused" and res["stage"] == "installation"
    assert any("member_sha256_mismatch" in r
               for r in res["installation"]["refusals"])


def test_i35_foreign_objects_preserved(tmp_path):
    scn = _single()
    ir = tmp_path / "gens"
    ir.mkdir()
    (ir / "keep.me").write_bytes(b"foreign")
    res = _integrate(scn, tmp_path, install_root=ir)
    assert res["ok"], res["refusals"]
    assert (ir / "keep.me").read_bytes() == b"foreign"


# =============================================================== group E
# installation lifecycle dispositions


def test_i40_install_pre_commit_refusal(tmp_path):
    """Install-root-as-file: controlled pre-commit refusal, never a
    fabricated publication."""
    scn = _single()
    f = tmp_path / "gens"
    f.write_bytes(b"blocker")
    res = _integrate(scn, tmp_path, install_root=f)
    assert res["state"] == "refused" and res["stage"] == "installation"
    assert res["installation"]["state"] == "refused"
    assert res["installation"]["publication"]["state"] == \
        "not_performed"


def test_i41_install_failure_pre_commit(tmp_path):
    """Deterministic foundation seam fault before the commit point:
    failed, never uncertain/published."""
    scn = _single()

    def boom(point, **kw):
        raise OSError("synthetic io fault")
    rti._TEST_SEAM = _seam_on(rti, "pre_rename", fn=boom)
    res = _integrate(scn, tmp_path)
    assert res["state"] == "failed" and res["stage"] == "installation"
    assert res["installation"]["state"] == "failed"


def test_i42_installation_stage_cancellation(tmp_path):
    """Cancel flag raised during installation (before commit):
    cancelled disposition, installation sub-envelope preserved."""
    scn = _single()
    sel = _sel(scn)
    # Probe the acquisition's checkpoint count; the flag goes true on
    # the SECOND post-acquisition consult — the handoff checkpoint
    # passes, the installation's own checkpoints cancel.
    probe_n = [0]

    def probe_cc():
        probe_n[0] += 1
        return False
    probe = ra.acquire(scn["ref"], authority=_auth(scn, ["runtime"]),
                       selection=sel, release_metadata=scn["meta"],
                       transport=_transport(scn),
                       staging_root=tmp_path / "probe",
                       cancel_check=probe_cc)
    assert probe["state"] == "completed", probe["refusals"]
    n = [0]

    def cancel_check():
        n[0] += 1
        return n[0] > probe_n[0] + 1
    res = _integrate(scn, tmp_path, cancel_check=cancel_check)
    assert res["state"] == "cancelled" and res["stage"] == "installation"
    assert res["installation"]["state"] == "cancelled"
    assert res["acquisition"]["state"] == "completed"


def test_i43_physical_rename_without_logical_confirmation(tmp_path):
    """Post-rename fault: physical commit complete, logical
    publication unconfirmed — uncertain, NEVER published."""
    scn = _single()

    def boom(point, **kw):
        raise OSError("post-rename fault")
    rti._TEST_SEAM = _seam_on(rti, "post_rename", fn=boom)
    res = _integrate(scn, tmp_path)
    assert res["state"] == "uncertain" and res["stage"] == "installation"
    inst = res["installation"]
    assert inst["state"] == "uncertain"
    assert inst["synthetic_publication"] in \
        ("committed_unconfirmed", "committed")
    assert res["ok"] is False
    assert res.get("reconciliation_required") is True


def test_i44_confirmed_publication_and_late_cancel(tmp_path):
    """A cancel flag raised only after the rename is never consulted:
    confirmed publication stands (post-commit cancellation is not
    re-read)."""
    scn = _single()
    flag = {"on": False}

    def late(point, **kw):
        flag["on"] = True
    rti._TEST_SEAM = _seam_on(rti, "post_rename", fn=late)
    res = _integrate(scn, tmp_path, cancel_check=lambda: flag["on"])
    assert res["ok"] is True and res["state"] == "published"
    assert res["installation"]["publication"]["state"] == "committed"


def test_i45_integrated_idempotent_retry(tmp_path):
    """Genuine end-to-end idempotency: two independently authorized
    integrated operations (fresh staging roots) — the second reaches
    existing-generation already_committed."""
    scn = _single()
    r1 = _integrate(scn, tmp_path, staging_root=tmp_path / "s1")
    r2 = _integrate(scn, tmp_path, staging_root=tmp_path / "s2")
    assert r1["ok"] and r2["ok"]
    assert r2["installation"]["idempotent"] is True
    assert r2["installation"]["synthetic_publication"] == \
        "already_committed"
    assert r1["operation"]["nonce"] != r2["operation"]["nonce"]


def test_i46_historical_commit_then_current_integrity_change(
        tmp_path):
    """A confirmed commit followed by member corruption: the retry
    refuses on current integrity evidence while the original
    publication record remains (history ≠ current integrity)."""
    scn = _single()
    r1 = _integrate(scn, tmp_path, staging_root=tmp_path / "s1")
    assert r1["ok"]
    gen_id = r1["installation"]["generation"]["id"]
    gdir = tmp_path / "gens" / "runtime-gens" / "sdcpp" / "cuda" \
        / ".generations" / gen_id
    (gdir / "members" / "sd.exe").write_bytes(b"corrupted")
    r2 = _integrate(scn, tmp_path, staging_root=tmp_path / "s2")
    assert r2["state"] == "refused"
    assert r2["ok"] is False
    assert any(r.startswith("generation_invalid:")
               for r in r2["installation"]["refusals"])
    # historical confirmed commit evidence preserved
    assert (tmp_path / "gens" / "runtime-gens" / "sdcpp" / "cuda"
            / ".generations"
            / f"{gen_id}.published.json").is_file()


def test_i47_post_installation_reporting_fault_ir5(tmp_path):
    """IR5 FAULT INJECTION: a coordinator-level fault after an actual
    successful installation result is obtained must preserve the
    confirmed publication — never downgrade it to failure or
    cancellation, never fabricate commit evidence."""
    scn = _single()

    def boom(point, **kw):
        raise RuntimeError("coordinator reporting fault")
    rint._TEST_SEAM = _seam_on(rint, "post_installation", fn=boom)
    res = _integrate(scn, tmp_path)
    # confirmed publication reported as such — with the composition
    # fault disclosed, not hidden
    assert res["ok"] is True
    assert res["state"] == "published"
    assert res["composition_fault"] == "RuntimeError"
    inst = res["installation"]
    assert inst["publication"]["state"] == "committed"
    assert inst["publication"]["record"] is not None
    # actual commit evidence on disk, not fabricated
    gen_id = inst["generation"]["id"]
    assert (tmp_path / "gens" / "runtime-gens" / "sdcpp" / "cuda"
            / ".generations" / gen_id).is_dir()
    assert (tmp_path / "gens" / "runtime-gens" / "sdcpp" / "cuda"
            / ".generations" / f"{gen_id}.published.json").is_file()


def test_i48_post_installation_fault_on_uncertain_stays_uncertain(
        tmp_path):
    """IR5: coordinator fault after an UNCERTAIN install result
    preserves the uncertain disposition — never a clean failure."""
    scn = _single()

    def boom(point, **kw):
        raise OSError("post-rename fault")

    def cboom(point, **kw):
        raise RuntimeError("coordinator composition fault")
    rti._TEST_SEAM = _seam_on(rti, "post_rename", fn=boom)
    rint._TEST_SEAM = _seam_on(rint, "post_installation", fn=cboom)
    res = _integrate(scn, tmp_path)
    assert res["state"] == "uncertain"
    assert res["ok"] is False
    assert res["composition_fault"] == "RuntimeError"
    assert res["reconciliation_required"] is True
    assert res["installation"]["state"] == "uncertain"


# =============================================================== group F
# replay, retries and structural API exclusion


def test_i50_external_envelope_unrepresentable(tmp_path):
    """The API excludes external acquisition envelopes by
    construction — signature exclusion, not a replay detector."""
    scn = _single()
    sel = _sel(scn)
    with pytest.raises(TypeError):
        rint.integrate(scn["ref"], authority=_auth(scn, list(sel)),
                       selection=sel, release_metadata=scn["meta"],
                       transport=_transport(scn),
                       staging_root=tmp_path, install_root=tmp_path,
                       acq={"forged": True})
    with pytest.raises(TypeError):
        rint.integrate(scn["ref"], authority=_auth(scn, list(sel)),
                       selection=sel, release_metadata=scn["meta"],
                       transport=_transport(scn),
                       staging_root=tmp_path, install_root=tmp_path,
                       receipt={"nonce": "x"})


def test_i51_same_occupied_staging_root_refused(tmp_path):
    scn = _single()
    sr = tmp_path / "staging"
    r1 = _integrate(scn, tmp_path, staging_root=sr)
    assert r1["ok"]
    r2 = _integrate(scn, tmp_path, staging_root=sr)
    assert r2["state"] == "refused" and r2["stage"] == "acquisition"
    assert "staging_destination_exists" in \
        r2["acquisition"]["refusals"]
    assert r2["installation"] is None


def test_i52_uncertain_publication_retry_disposition(tmp_path):
    """After an uncertain publication (renamed, record absent) a fresh
    authorized retry hits the existing-generation classification —
    refused, never silently adopted."""
    scn = _single()

    def boom(point, **kw):
        raise OSError("record write fault")
    rti._TEST_SEAM = _seam_on(rti, "pre_record", fn=boom)
    r1 = _integrate(scn, tmp_path, staging_root=tmp_path / "s1")
    assert r1["state"] == "uncertain"
    rti._TEST_SEAM = None
    r2 = _integrate(scn, tmp_path, staging_root=tmp_path / "s2")
    assert r2["state"] == "refused"
    assert any(r.startswith("generation_uncommitted:")
               for r in r2["installation"]["refusals"])


def test_i53_cancelled_acquisition_retry(tmp_path):
    """A cancelled acquisition leaves caller-owned staging; an
    independently authorized retry on a fresh root succeeds."""
    scn = _single()
    r1 = _integrate(scn, tmp_path, staging_root=tmp_path / "s1",
                    cancel_check=lambda: True)
    assert r1["state"] == "cancelled"
    r2 = _integrate(scn, tmp_path, staging_root=tmp_path / "s2")
    assert r2["ok"], r2["refusals"]


# =============================================================== group G
# concurrency and resource ownership


def test_i60_concurrent_same_roots_fail_closed(tmp_path):
    """Two concurrent operations on the SAME staging/install roots:
    deterministic staging collision — at most one completes; the
    other refuses, never interleaves."""
    scn = _single()
    results = {}

    def run(tag):
        results[tag] = _integrate(scn, tmp_path,
                                  staging_root=tmp_path / "staging",
                                  install_root=tmp_path / "gens")
    threads = [threading.Thread(target=run, args=(i,))
               for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    states = sorted(r["state"] for r in results.values())
    ok = [r for r in results.values() if r["ok"]]
    assert len(ok) <= 1
    assert all(r["state"] in ("published", "refused")
               for r in results.values()), states
    refused = [r for r in results.values() if not r["ok"]]
    for r in refused:
        assert r["installation"] is None
        assert r["acquisition"]["refusals"]


def test_i61_concurrent_distinct_staging_roots(tmp_path):
    """Distinct staging roots, same install component: existing
    atomic component-lock semantics serialize; both complete or one
    refuses component_locked — never a corrupted interleave."""
    scn = _single()
    results = {}

    def run(tag):
        results[tag] = _integrate(
            scn, tmp_path, staging_root=tmp_path / f"s{tag}",
            install_root=tmp_path / "gens")
    threads = [threading.Thread(target=run, args=(i,))
               for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    pubs = [r for r in results.values() if r["ok"]]
    assert len(pubs) >= 1
    for r in results.values():
        if r["ok"]:
            assert r["installation"]["synthetic_publication"] in \
                ("committed", "already_committed")
        else:
            assert r["state"] == "refused"


def test_i62_resources_deterministically_closed(tmp_path):
    """After a completed operation, staged member files are closed —
    deletion/move is possible (Windows open-handle check)."""
    scn = _single()
    res = _integrate(scn, tmp_path)
    assert res["ok"]
    staged = (tmp_path / "staging"
              / res["acquisition"]["staging"]["dir"] / "members")
    for f in staged.iterdir():
        f.write_bytes(b"rewrite-ok")   # fails if a handle is held


def test_i63_cancel_callback_exception_controlled(tmp_path):
    scn = _single()

    def bad_cancel():
        raise RuntimeError("callback fault")
    res = _integrate(scn, tmp_path, cancel_check=bad_cancel)
    assert res["ok"] is False
    assert res["state"] in ("failed", "refused", "cancelled")
    assert res["installation"] is None


# =============================================================== group H
# restart and reconciliation boundaries


def test_i70_reconcile_observes_install_namespace_only(tmp_path):
    """Supported observational reconciliation sees the committed
    generation — and does NOT observe or claim acquisition staging."""
    scn = _single()
    res = _integrate(scn, tmp_path)
    assert res["ok"]
    rec = rti.reconcile(tmp_path / "gens")
    assert rec["ok"], rec["refusals"]
    flat = str(rec)
    assert "generation_committed" in flat
    # acquisition staging is never classified by install reconcile
    assert "racq-" not in str(
        rec.get("staging", [])), "reconcile must not scan racq-*"


def test_i71_abandoned_install_staging_classified_not_adopted(
        tmp_path):
    """An abandoned installation attempt dir is CLASSIFIED by
    reconcile — never adopted, repaired or selected."""
    scn = _single()
    res = _integrate(scn, tmp_path)
    assert res["ok"]
    # Produce a REAL abandoned attempt: fault injected just after the
    # owned staging record is written — the dir + sidecar persist.
    def boom(point, **kw):
        raise OSError("abandon attempt")
    rti._TEST_SEAM = _seam_on(rti, "staging_created", fn=boom)
    r2 = _integrate(scn, tmp_path, staging_root=tmp_path / "s2")
    assert r2["state"] == "failed"
    rti._TEST_SEAM = None
    sroot = tmp_path / "gens" / "runtime-gens" / "sdcpp" / "cuda" \
        / ".staging"
    abandoned = [d for d in sroot.iterdir()]
    assert abandoned
    rec = rti.reconcile(tmp_path / "gens")
    flat = str(rec)
    assert "abandoned_attempt_owned" in flat
    for d in abandoned:
        assert d.is_dir()          # preserved, never deleted


def test_i72_no_resumable_handoff_api():
    """The coordinator accepts no persisted/resumption identity —
    handoff is in-process only, by signature."""
    import inspect
    params = set(inspect.signature(rint.integrate).parameters)
    for banned in ("acq", "receipt", "handoff", "operation",
                   "resume", "envelope", "kwargs"):
        assert banned not in params


# =============================================================== group I
# isolation transition, coordinator audit and contract preservation


def test_i80_a87_exact_path_registry_complete():
    """Every authorized path exists; no unauthorized backend file
    mentions the acquisition foundation."""
    root = Path(ra.__file__).resolve().parents[2]
    for rel in _ACQ_CONSUMERS:
        assert (root / rel).is_file(), rel
    assert _acq_mention_hits(root) == []


def test_i81_a87_negative_fixtures_detect_decoys(tmp_path):
    """Permanent negative fixtures: similarly named and unrelated
    files mentioning the foundation are FLAGGED, not skipped."""
    (tmp_path / "app" / "domain").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    # decoy: filename contains the token at a NON-authorized path
    (tmp_path / "app" / "domain" / "runtime_acquisition_evil.py"
     ).write_text("import runtime_acquisition\n")
    # decoy: unrelated file mentioning the literal
    (tmp_path / "app" / "domain" / "totally_unrelated.py"
     ).write_text("x = 'runtime_acquisition'\n")
    # decoy: similarly named test file
    (tmp_path / "tests" / "test_runtime_acquisition_fake.py"
     ).write_text("import runtime_acquisition\n")
    # authorized path containing the literal is legitimately skipped
    (tmp_path / "app" / "domain" / "runtime_integration.py"
     ).write_text("from app.domain import runtime_acquisition\n")
    (tmp_path / "app" / "domain" / "runtime_acquisition.py"
     ).write_text("# self\n")
    hits = _acq_mention_hits(tmp_path)
    assert sorted(hits) == [
        "app/domain/runtime_acquisition_evil.py",
        "app/domain/totally_unrelated.py",
        "tests/test_runtime_acquisition_fake.py"]


def test_i82_coordinator_ast_audit(tmp_path):
    """Additive coordinator isolation audit — exact module AND symbol
    allowlist, banned imports/identifiers, no dynamic import surface.
    Exercises the independently testable audit helper on the actual
    production source."""
    src = Path(rint.__file__).read_text(encoding="utf-8")
    assert _audit_coordinator_source(src) == []


def test_i83_coordinator_reference_isolation():
    """Recursive backend scan: no unauthorized file may mention the
    coordinator — a production entry point importing it would fail."""
    root = Path(rint.__file__).resolve().parents[2]
    hits = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        if rel in _COORD_CONSUMERS:
            continue
        txt = f.read_text(encoding="utf-8", errors="replace")
        if "runtime_integration" in txt:
            hits.append(rel)
    assert hits == []


def test_i84_coordinator_reference_negative_fixtures(tmp_path):
    """Negative fixtures for the coordinator-reference audit:
    unauthorized mentions and similarly named files are flagged."""
    (tmp_path / "app" / "domain").mkdir(parents=True)
    (tmp_path / "main.py").write_text("import runtime_integration\n")
    (tmp_path / "app" / "domain" / "runtime_integration_bad.py"
     ).write_text("import runtime_integration\n")
    (tmp_path / "app" / "domain" / "runtime_integration.py"
     ).write_text("# self\n")
    hits = []
    for f in tmp_path.rglob("*.py"):
        rel = f.relative_to(tmp_path).as_posix()
        if rel in _COORD_CONSUMERS:
            continue
        if "runtime_integration" in f.read_text():
            hits.append(rel)
    assert sorted(hits) == ["app/domain/runtime_integration_bad.py",
                            "main.py"]


def test_i85_contract_identity_preservation():
    assert ra.RACQ_VERSION == "racq:v0"
    assert rti.CONTRACT == "rgen:v0"
    assert rr.RREF_VERSION == "rref:v0"
    # operation evidence is internal — no public rint contract
    assert not hasattr(rint, "RINT_VERSION")
    assert not hasattr(rint, "CONTRACT")


def test_i86_all_terminal_states_non_executable(tmp_path):
    """Every composed terminal disposition — published, refused,
    failed, cancelled, uncertain, idempotent and confirmed-
    historical-commit-with-current-integrity-degradation — carries
    the five production non-activation declarations."""
    scn = _single()
    states = {}
    states["published"] = _integrate(
        scn, tmp_path / "a", staging_root=tmp_path / "a" / "s")
    states["refused"] = _integrate(
        scn, tmp_path / "b", authority=None)
    states["cancelled"] = _integrate(
        scn, tmp_path / "c", cancel_check=lambda: True)

    def bad_transport(url):
        raise OSError("synthetic transport fault")
    states["failed"] = _integrate(
        scn, tmp_path / "d", staging_root=tmp_path / "d" / "s",
        transport=bad_transport)

    def boom(point, **kw):
        raise OSError("post-rename fault")
    rti._TEST_SEAM = _seam_on(rti, "post_rename", fn=boom)
    states["uncertain"] = _integrate(
        scn, tmp_path / "e", staging_root=tmp_path / "e" / "s")
    rti._TEST_SEAM = None

    states["idempotent"] = _integrate(
        scn, tmp_path / "f", staging_root=tmp_path / "f" / "s",
        install_root=tmp_path / "a" / "gens")
    assert states["idempotent"]["installation"]["idempotent"] is True

    # confirmed historical commit + current integrity degradation:
    # the refusal disposition still carries the declarations
    gen_id = states["published"]["installation"]["generation"]["id"]
    gdir = (tmp_path / "a" / "gens" / "runtime-gens" / "sdcpp"
            / "cuda" / ".generations" / gen_id)
    (gdir / "members" / "sd.exe").write_bytes(b"corrupted")
    states["degraded_refused"] = _integrate(
        scn, tmp_path / "g", staging_root=tmp_path / "g" / "s",
        install_root=tmp_path / "a" / "gens")
    assert states["degraded_refused"]["state"] == "refused"

    for name, res in states.items():
        assert _decls(res) == EXPECTED_DECLS, name
    for res in states.values():
        for sub in ("acquisition", "installation"):
            if res[sub] is not None:
                assert all(res[sub][k] == v
                           for k, v in EXPECTED_DECLS.items())


def test_i87_standalone_install_fabricability_unchanged(tmp_path):
    """Documented boundary (DEC-13): the integrated API excludes
    external envelopes, while STANDALONE synthetic install retains
    its accepted fabricability limitation — asserted honestly."""
    scn = _inst_single()
    acq, src = _fake_acq(scn, tmp_path)
    res = rti.install(scn["ref"], acq, authority=None,
                      source_root=src, install_root=tmp_path / "g")
    # standalone install still consumes a fabricated envelope — the
    # accepted limitation; the INTEGRATED api cannot (test_i50)
    assert res["state"] in ("published", "refused", "failed")


# =============================================================== group J
# H1-H5 acceptance hardening — permanent regression evidence


def test_j01_h1_acquisition_receives_operation_owned_reference(
        tmp_path, monkeypatch):
    """H1: genuine acquisition receives the validated operation-owned
    normalized reference — never the caller's mutable input alias —
    and installation receives the IDENTICAL context object. A
    recording wrapper delegates to the genuine acquire()/install();
    nothing is fabricated."""
    scn = _single()
    caller_ref = copy.deepcopy(scn["ref"])
    seen = {}
    orig_acq = ra.acquire
    orig_inst = rti.install

    def rec_acq(ref, **kw):
        seen["acq_obj"] = ref
        seen["acq_snapshot"] = copy.deepcopy(ref)
        return orig_acq(ref, **kw)

    def rec_inst(ref, *a, **kw):
        seen["inst_obj"] = ref
        return orig_inst(ref, *a, **kw)
    monkeypatch.setattr(ra, "acquire", rec_acq)
    monkeypatch.setattr(rti, "install", rec_inst)
    res = _integrate(scn, tmp_path, ref=caller_ref)
    assert res["ok"], res["refusals"]
    # actual acquisition argument identity: NOT the caller-owned dict
    assert seen["acq_obj"] is not caller_ref
    # ... and its content is exactly the validated normalized ref
    expected = rr.validate_reference(caller_ref)["reference"]
    assert seen["acq_snapshot"] == expected
    # identical normalized context object across acquisition and
    # installation (same supplied context, never a reconstruction)
    assert seen["inst_obj"] is seen["acq_obj"]
    assert res["operation"]["reference_digest"] == \
        rr.reference_digest(expected)


def test_j02_h1_caller_ref_mutation_cannot_substitute_context(
        tmp_path, monkeypatch):
    """H1: the caller mutates its own ref dict inside an authorized
    callback (transport). The reference object handed to genuine
    acquisition is unaffected operation-owned context — mutation
    cannot silently substitute operation content."""
    scn = _single()
    caller_ref = copy.deepcopy(scn["ref"])
    expected = rr.validate_reference(caller_ref)["reference"]
    seen = {}
    orig_acq = ra.acquire

    def rec_acq(ref, **kw):
        seen["obj"] = ref
        return orig_acq(ref, **kw)
    monkeypatch.setattr(ra, "acquire", rec_acq)
    real = _transport(scn)

    def transport(url):
        caller_ref["flavor"] = "mutated"          # caller-side mutation
        caller_ref["archives"].clear()
        return real(url)
    res = _integrate(scn, tmp_path, ref=caller_ref,
                     transport=transport)
    assert res["ok"], res["refusals"]
    # the acquisition argument is the operation-owned context, and
    # the caller's post-hoc mutation could not touch it
    assert seen["obj"] is not caller_ref
    assert seen["obj"] == expected
    assert res["operation"]["reference_digest"] == \
        rr.reference_digest(expected)


def test_j03_h2_aggregate_budget_exact_boundary(tmp_path, monkeypatch):
    """H2: an aggregate payload whose accounting lands EXACTLY at the
    supported boundary is accepted — the operation completes
    genuinely at the limit."""
    scn = _single()
    meta = copy.deepcopy(scn["meta"])
    # a structurally valid, never-matching extra release entry carries
    # the padding — the real entry still resolves genuinely
    pad = {"release_id": 424242, "tag_name": "", "assets": []}
    meta_list = [meta, pad]
    _, base = rint._bounded_structure(meta_list)
    assert base > 0
    budget = base + 100
    pad["tag_name"] = "t" * 100                    # exactly +100 bytes
    reason, total = rint._bounded_structure(meta_list)
    assert reason == "ok" and total == budget
    monkeypatch.setattr(rint, "_MAX_META_BYTES", budget)
    res = _integrate(scn, tmp_path, meta=meta_list)
    assert res["ok"], res["refusals"]


def test_j04_h2_aggregate_budget_exceeded(tmp_path, monkeypatch):
    """H2: one byte over the aggregate boundary refuses BEFORE any
    transport, acquisition or managed write."""
    scn = _single()
    meta = copy.deepcopy(scn["meta"])
    pad = {"release_id": 424242, "tag_name": "", "assets": []}
    meta_list = [meta, pad]
    _, base = rint._bounded_structure(meta_list)
    budget = base + 99
    pad["tag_name"] = "t" * 100                    # total = budget + 1
    monkeypatch.setattr(rint, "_MAX_META_BYTES", budget)
    reason, total = rint._bounded_structure(meta_list)
    assert reason == "over_bound" and total == budget + 1
    calls = []

    def transport(url):
        calls.append(url)
        return iter([scn["urls"][url]])
    res = _integrate(scn, tmp_path, meta=meta_list,
                     transport=transport)
    assert res["state"] == "refused"
    assert res["stage"] == "validating"
    assert res["refusals"] == ["release_metadata_over_bound"]
    assert res["acquisition"] is None
    assert calls == []
    assert not (tmp_path / "staging").exists()


def test_j05_h2_individually_valid_strings_aggregate_exceed(
        tmp_path, monkeypatch):
    """H2: every string individually under the per-string bound, but
    the aggregate representation exceeds the budget — refused."""
    scn = _single()
    meta = copy.deepcopy(scn["meta"])
    meta_list = [meta] + [
        {"release_id": 500000 + i, "tag_name": "u" * 600,
         "assets": []}
        for i in range(5)]
    reason, total = rint._bounded_structure(meta_list)
    assert reason == "ok"               # under the default 8 MiB
    monkeypatch.setattr(rint, "_MAX_META_BYTES", total - 1)
    calls = []

    def transport(url):
        calls.append(url)
        return iter([scn["urls"][url]])
    res = _integrate(scn, tmp_path, meta=meta_list,
                     transport=transport)
    assert res["state"] == "refused"
    assert res["stage"] == "validating"
    assert res["refusals"] == ["release_metadata_over_bound"]
    assert res["acquisition"] is None
    assert calls == []
    assert not (tmp_path / "staging").exists()


def test_j06_h2_excessive_nesting_refused(tmp_path):
    """H2: nesting beyond the depth bound refuses — before transport
    or any managed write."""
    scn = _single()
    deep = scn["meta"]
    for _ in range(rint._MAX_META_DEPTH + 1):
        deep = {"k": deep}
    calls = []

    def transport(url):
        calls.append(url)
        return iter([scn["urls"][url]])
    res = _integrate(scn, tmp_path, meta=deep, transport=transport)
    assert res["state"] == "refused"
    assert res["stage"] == "validating"
    assert res["refusals"] == ["release_metadata_over_bound"]
    assert res["acquisition"] is None
    assert calls == []
    assert not (tmp_path / "staging").exists()


def test_j07_h2_cyclic_structures_refused_promptly(tmp_path):
    """H2: cyclic structures are detected via the active-path id set
    and rejected promptly — never by exhausting traversal bounds."""
    scn = _single()
    calls = []

    def transport(url):
        calls.append(url)
        return iter([scn["urls"][url]])
    # self-referential release metadata
    cyc = {"release_id": 1, "tag_name": "v1", "assets": []}
    cyc["self"] = cyc
    r1 = _integrate(scn, tmp_path / "a", meta=cyc,
                    transport=transport)
    assert r1["state"] == "refused"
    assert r1["stage"] == "validating"
    assert r1["refusals"] == ["release_metadata_cyclic"]
    assert r1["acquisition"] is None
    # mutual cycle inside selection
    sel = _sel(scn)
    other = {"sel": sel}
    sel["other"] = other
    r2 = _integrate(scn, tmp_path / "b", selection=sel,
                    transport=transport)
    assert r2["state"] == "refused"
    assert r2["stage"] == "validating"
    assert r2["refusals"] == ["selection_cyclic"]
    assert r2["acquisition"] is None
    assert calls == []


def test_j08_h2_invalid_selection_values_not_coerced(tmp_path):
    """H2: non-bool selection flags are refused by the existing
    acquisition contract — never silently coerced by the
    coordinator."""
    scn = _single()
    auth = _auth(scn, ["runtime"])      # valid permit regardless of flag
    for flag in (1, "yes", [True]):
        res = _integrate(scn, tmp_path / str(flag)[0],
                         selection={"runtime": flag}, authority=auth)
        assert res["state"] == "refused"
        assert res["stage"] == "acquisition"
        assert any(r.startswith("selection_flag_invalid")
                   for r in res["acquisition"]["refusals"])
        assert res["installation"] is None


def test_j09_h2_unsupported_input_types_refused(tmp_path):
    """H2: inputs outside the exact supported JSON-shaped type set —
    opaque objects, non-string dict keys, non-finite floats and ints
    beyond signed-64 — refuse before transport or writes."""
    scn = _single()
    calls = []

    def transport(url):
        calls.append(url)
        return iter([scn["urls"][url]])
    metas = [
        {"release_id": 1, "tag_name": "v1", "assets": [object()]},
        {"release_id": 1, "tag_name": "v1", "assets": [],
         "x": float("nan")},
        {"release_id": 1, "tag_name": "v1", "assets": [],
         "x": float("inf")},
        {"release_id": 1, "tag_name": "v1", "assets": [],
         "x": 10 ** 100},
    ]
    for i, m in enumerate(metas):
        res = _integrate(scn, tmp_path / f"m{i}", meta=m,
                         transport=transport)
        assert res["state"] == "refused", i
        assert res["stage"] == "validating", i
        assert res["refusals"] == ["release_metadata_unsupported"], i
        assert res["acquisition"] is None, i
    sel = _sel(scn)
    sel[1] = True                                # non-string dict key
    res = _integrate(scn, tmp_path / "s", selection=sel,
                     transport=transport)
    assert res["state"] == "refused"
    assert res["stage"] == "validating"
    assert res["refusals"] == ["selection_unsupported"]
    assert res["acquisition"] is None
    assert calls == []


def test_j10_h3_audit_negative_fixtures_detect():
    """H3: permanent negative fixtures exercising the ACTUAL audit
    helper — every snippet must produce at least one violation."""
    bad = {
        "stdlib_unauthorized": "import os\n",
        "dotted_root_bypass":
            "import app.domain.runtime_acquisition\n",
        "dotted_from_bypass":
            "from app.domain.runtime_acquisition import acquire\n",
        "domain_unauthorized":
            "from app.domain import runtime_integrity\n",
        "similar_name_unauthorized":
            "from app.domain import runtime_acquisition_evil\n",
        "unauth_symbol_permitted_module":
            "from pathlib import Path, PurePath\n",
        "network_dependency": "import requests\n",
        "execution_dependency": "import subprocess\n",
        "db_dependency": "import sqlalchemy\n",
        "registry_dependency":
            "from app.domain import ReferenceRegistry\n",
        "dynamic_import": "x = __import__('os')\n",
        "importlib": "import importlib\n",
        "relative_import": "from . import sibling\n",
        "relative_parent":
            "from ..domain import runtime_acquisition\n",
        "wildcard_import": "from app.domain import *\n",
        "aliased_unauthorized": "import os as o\n",
        "aliased_domain_unauthorized":
            "from app.domain import runtime_registry as rr\n",
        "async_surface": "async def f():\n    pass\n",
    }
    for name, src in bad.items():
        assert _audit_coordinator_source(src), \
            f"{name} produced no violation"


def test_j11_h3_audit_positive_fixtures_accept():
    """H3: positive fixtures — the exact authorized imports must be
    accepted by the audit helper, and the actual coordinator
    production source is clean."""
    good = [
        "import copy\nimport math\nimport secrets\n",
        "from pathlib import Path\n",
        "from __future__ import annotations\n",
        "from app.domain import runtime_acquisition as ra\n",
        ("from app.domain import runtime_acquisition, "
         "runtime_installation, runtime_reference\n"),
        "import copy as _copy\nimport secrets as _s\n",
    ]
    for src in good:
        assert _audit_coordinator_source(src) == [], src
    real = Path(rint.__file__).read_text(encoding="utf-8")
    assert _audit_coordinator_source(real) == []


_LOCK_CHILD = """\
import os, sys, time
root, ready, release = sys.argv[1:4]
os.makedirs(root, exist_ok=True)
fh = open(os.path.join(root, ".gens.lock"), "a+b")
try:
    try:
        import msvcrt
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    except ImportError:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(3)
with open(ready, "w") as f:
    f.write("held")
deadline = time.monotonic() + 120
while not os.path.exists(release) and time.monotonic() < deadline:
    time.sleep(0.05)
fh.close()
"""


def test_j12_h4_cross_process_install_root_contention(tmp_path):
    """H4: GENUINE integrated cross-process verification — a child
    process holds the real OS byte-range lock on the install root's
    .gens.lock carrier; the integrated operation's acquisition
    completes (staging really occurs), then installation refuses
    install_root_locked — nothing committed, nothing published.
    After explicit release a subsequent authorized operation
    proceeds. Synchronization is explicit: readiness flag, lock-held
    evidence (the refusal itself), bounded waits, explicit release,
    guaranteed child termination."""
    scn = _single()
    gens = tmp_path / "gens"
    ready = tmp_path / "child.ready"
    release = tmp_path / "child.release"
    proc = subprocess.Popen(
        [sys.executable, "-c", _LOCK_CHILD,
         str(gens), str(ready), str(release)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        # explicit readiness: flag file or early child exit
        assert _bounded_wait(
            lambda: ready.exists() or proc.poll() is not None, 30)
        assert ready.exists(), \
            f"lock child failed early rc={proc.returncode}"
        res = _integrate(scn, tmp_path,
                         staging_root=tmp_path / "s1",
                         install_root=gens)
        assert res["state"] == "refused"
        assert res["stage"] == "installation"
        # acquisition genuinely completed — caller-owned racq-*
        # staging persists (contention is install-root, not staging)
        acq = res["acquisition"]
        assert acq["state"] == "completed"
        assert (tmp_path / "s1" / acq["staging"]["dir"]).is_dir()
        inst = res["installation"]
        assert inst["state"] == "refused"
        assert "install_root_locked" in inst["refusals"]
        # no unauthorized generation publication: nothing committed,
        # no logical publication confirmation
        assert inst["publication"]["state"] == "not_performed"
        genroot = gens / "runtime-gens" / "sdcpp" / "cuda" \
            / ".generations"
        assert not genroot.exists() or not any(genroot.iterdir())
        assert _decls(res) == EXPECTED_DECLS
        for sub in (acq, inst):
            assert all(sub[k] == v for k, v in EXPECTED_DECLS.items())
    finally:
        release.write_text("release")
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=30)
        if proc.poll() is None:
            proc.kill()
    # subsequent authorized operation proceeds after release
    r2 = _integrate(scn, tmp_path, staging_root=tmp_path / "s2",
                    install_root=gens)
    assert r2["ok"], r2["refusals"]
    assert r2["installation"]["publication"]["state"] == "committed"


def test_j13_h5_callback_cwd_mutation_preserves_roots(
        tmp_path, monkeypatch):
    """H5: relative roots are pinned against the entry-time working
    directory — a caller transport callback that changes the process
    cwd mid-operation cannot redirect acquisition or installation."""
    scn = _single()
    monkeypatch.chdir(tmp_path)
    other = tmp_path / "other-cwd"
    other.mkdir()
    real = _transport(scn)
    orig = os.getcwd()

    def transport(url):
        os.chdir(other)                     # caller callback mutates cwd
        return real(url)
    try:
        res = _integrate(scn, tmp_path,
                         staging_root=Path("rel-staging"),
                         install_root="rel-gens",
                         transport=transport)
    finally:
        os.chdir(orig)
    assert res["ok"], res["refusals"]
    sdir = res["acquisition"]["staging"]["dir"]
    # writes landed in the entry-time operation context, never under
    # the mutated callback cwd
    assert (tmp_path / "rel-staging" / sdir).is_dir()
    assert not (other / "rel-staging").exists()
    assert not (other / "rel-gens").exists()
    gen = tmp_path / "rel-gens" / "runtime-gens" / "sdcpp" / "cuda" \
        / ".generations" / res["installation"]["generation"]["id"]
    assert gen.is_dir()


def test_j14_h5_supported_root_arrangements(tmp_path):
    """H5: permanent evidence for supported root arrangements under
    the existing namespace-isolation policy — equal roots and
    non-namespace containment both complete genuinely."""
    scn = _single()
    # equal roots: racq-* staging and the runtime-gens namespace
    # coexist as disjoint children of the same root
    same = tmp_path / "same-root"
    r1 = _integrate(scn, tmp_path, staging_root=same,
                    install_root=same)
    assert r1["ok"], r1["refusals"]
    assert (same / r1["acquisition"]["staging"]["dir"]).is_dir()
    assert (same / "runtime-gens" / "sdcpp" / "cuda"
            / ".generations"
            / r1["installation"]["generation"]["id"]).is_dir()
    # install root nested inside the staging root, OFF the racq-*
    # staging dir and off the managed namespace — non-ambiguous
    r2 = _integrate(scn, tmp_path, staging_root=tmp_path / "c2" / "h",
                    install_root=tmp_path / "c2" / "h" / "gens")
    assert r2["ok"], r2["refusals"]
    # staging root inside the install root at a non-namespace path —
    # not inside runtime-gens, hence non-ambiguous
    ir3 = tmp_path / "c3" / "gens"
    r3 = _integrate(scn, tmp_path, staging_root=ir3 / "hold",
                    install_root=ir3)
    assert r3["ok"], r3["refusals"]
    assert (ir3 / "hold" / r3["acquisition"]["staging"]["dir"]
            ).is_dir()


def test_j15_h5_lexical_alias_normalization(tmp_path, monkeypatch):
    """H5: `..`/`.` segments and mixed separators resolve to the same
    intended operation context — lexical aliases cannot redirect
    managed writes."""
    scn = _single()
    monkeypatch.chdir(tmp_path)
    res = _integrate(scn, tmp_path,
                     staging_root="sub/../rel-staging",
                     install_root="./rel-gens")
    assert res["ok"], res["refusals"]
    sdir = res["acquisition"]["staging"]["dir"]
    assert (tmp_path / "rel-staging" / sdir).is_dir()
    gen = tmp_path / "rel-gens" / "runtime-gens" / "sdcpp" / "cuda" \
        / ".generations" / res["installation"]["generation"]["id"]
    assert gen.is_dir()


def _make_dir_link(link: Path, target: Path):
    """Create a directory symlink or junction. Returns True when the
    reparse point actually exists."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    cp = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        check=False, capture_output=True, text=True)
    return cp.returncode == 0 and link.exists()


def test_j16_h5_reparse_staging_root_refused(tmp_path):
    """H5: under the existing supported policy a reparse point in the
    staging root chain refuses acquisition BEFORE any write through
    it — no managed content lands behind the link."""
    target = tmp_path / "real-staging"
    link = tmp_path / "link-staging"
    target.mkdir()
    if not _make_dir_link(link, target):
        pytest.fail(
            "directory reparse point could not be created in this "
            "environment (symlink and junction both unavailable)")
    scn = _single()
    calls = []

    def transport(url):
        calls.append(url)
        return iter([scn["urls"][url]])
    res = _integrate(scn, tmp_path, staging_root=link,
                     transport=transport)
    assert res["state"] == "refused"
    assert res["stage"] == "acquisition"
    assert "staging_root_reparse" in res["acquisition"]["refusals"]
    assert res["installation"] is None
    # nothing was written through the reparse point
    assert list(target.iterdir()) == []
    assert calls == []


# =============================================================== group K
# F2 exact-type input custody — subclass refusal BEFORE any caller-
# controlled traversal, conversion or copy hook can execute.


def _spy_classes(log):
    """Recording subclasses of every supported container/scalar type.
    Any caller-overridable method invoked during the coordinator's
    bounded traversal, validation or snapshot path is appended to the
    shared `log` — an empty log after refusal proves non-execution."""
    class HDict(dict):
        def __len__(self):
            log.append("dict.__len__")
            return super().__len__()

        def items(self):
            log.append("dict.items")
            return super().items()

        def __iter__(self):
            log.append("dict.__iter__")
            return super().__iter__()

        def __getitem__(self, k):
            log.append("dict.__getitem__")
            return super().__getitem__(k)

        def get(self, *a):
            log.append("dict.get")
            return super().get(*a)

        def __deepcopy__(self, memo):
            log.append("dict.__deepcopy__")
            return dict(self)

        def __reduce_ex__(self, p):
            log.append("dict.__reduce_ex__")
            return super().__reduce_ex__(p)

    class HList(list):
        def __len__(self):
            log.append("list.__len__")
            return super().__len__()

        def __iter__(self):
            log.append("list.__iter__")
            return super().__iter__()

        def __getitem__(self, k):
            log.append("list.__getitem__")
            return super().__getitem__(k)

        def __deepcopy__(self, memo):
            log.append("list.__deepcopy__")
            return list(self)

        def __reduce_ex__(self, p):
            log.append("list.__reduce_ex__")
            return super().__reduce_ex__(p)

    class HTuple(tuple):
        def __len__(self):
            log.append("tuple.__len__")
            return super().__len__()

        def __iter__(self):
            log.append("tuple.__iter__")
            return super().__iter__()

        def __getitem__(self, k):
            log.append("tuple.__getitem__")
            return super().__getitem__(k)

        def __deepcopy__(self, memo):
            log.append("tuple.__deepcopy__")
            return self

        def __reduce_ex__(self, p):
            log.append("tuple.__reduce_ex__")
            return super().__reduce_ex__(p)

    class HStr(str):
        def __len__(self):
            log.append("str.__len__")
            return super().__len__()

        def encode(self, *a, **k):
            log.append("str.encode")
            return super().encode(*a, **k)

        def strip(self, *a):
            log.append("str.strip")
            return super().strip(*a)

        def __deepcopy__(self, memo):
            log.append("str.__deepcopy__")
            return self

        def __reduce_ex__(self, p):
            log.append("str.__reduce_ex__")
            return super().__reduce_ex__(p)

    class HInt(int):
        def __lt__(self, o):
            log.append("int.__lt__")
            return super().__lt__(o)

        def __float__(self):
            log.append("int.__float__")
            return super().__float__()

        def __deepcopy__(self, memo):
            log.append("int.__deepcopy__")
            return self

        def __reduce_ex__(self, p):
            log.append("int.__reduce_ex__")
            return super().__reduce_ex__(p)

    class HFloat(float):
        def __float__(self):
            log.append("float.__float__")
            return super().__float__()

        def __deepcopy__(self, memo):
            log.append("float.__deepcopy__")
            return self

        def __reduce_ex__(self, p):
            log.append("float.__reduce_ex__")
            return super().__reduce_ex__(p)

    return HDict, HList, HTuple, HStr, HInt, HFloat


def _assert_clean_refusal(res, tmp_path, code):
    """Shared terminal-shape assertions for validating-stage refusals:
    no acquisition, no installation, no managed writes anywhere under
    the operation roots, and all five non-activation declarations."""
    assert res["state"] == "refused"
    assert res["stage"] == "validating"
    assert res["refusals"] == [code]
    assert res["acquisition"] is None
    assert res["installation"] is None
    assert _decls(res) == EXPECTED_DECLS
    assert not (tmp_path / "staging").exists()
    assert not (tmp_path / "gens").exists()


def test_k01_n1_dict_subclass_selection_refused(tmp_path):
    """N01: a dict subclass at the selection entry is refused before
    any of its hooks can run — len/items/get/deepcopy never invoked."""
    scn = _single()
    log = []
    HDict, _, _, _, _, _ = _spy_classes(log)
    calls = []

    def transport(url):
        calls.append(url)
        return iter([b""])
    res = _integrate(scn, tmp_path,
                     selection=HDict({"runtime": True}),
                     authority=_auth(scn, ["runtime"]),
                     transport=transport)
    _assert_clean_refusal(res, tmp_path, "selection_unsupported")
    assert log == []
    assert calls == []


def test_k02_n1_dict_subclass_metadata_refused(tmp_path):
    """N02: a dict subclass at the release-metadata entry is refused
    before its hooks can run."""
    scn = _single()
    log = []
    HDict, _, _, _, _, _ = _spy_classes(log)
    res = _integrate(scn, tmp_path,
                     meta=HDict(copy.deepcopy(scn["meta"])))
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_k03_n1_nested_dict_subclass_refused(tmp_path):
    """N03: a dict subclass NESTED inside otherwise-valid metadata is
    refused — exact-type enforcement traverses the whole structure."""
    scn = _single()
    log = []
    HDict, _, _, _, _, _ = _spy_classes(log)
    meta = copy.deepcopy(scn["meta"])
    meta["assets"] = [HDict(meta["assets"][0])]
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_k04_n1_nested_list_subclass_refused(tmp_path):
    """N04: a list subclass nested inside metadata is refused before
    its __iter__/__getitem__ can run."""
    scn = _single()
    log = []
    _, HList, _, _, _, _ = _spy_classes(log)
    meta = copy.deepcopy(scn["meta"])
    meta["assets"] = HList(meta["assets"])
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_k05_n1_nested_tuple_subclass_refused(tmp_path):
    """N05: a tuple subclass nested inside metadata is refused."""
    scn = _single()
    log = []
    _, _, HTuple, _, _, _ = _spy_classes(log)
    meta = copy.deepcopy(scn["meta"])
    meta["release_id"] = HTuple((1,))
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_k06_n1_str_subclass_value_refused(tmp_path):
    """N06: a str subclass used as a VALUE is refused before its
    encode/len hooks can run."""
    scn = _single()
    log = []
    _, _, _, HStr, _, _ = _spy_classes(log)
    meta = copy.deepcopy(scn["meta"])
    meta["tag_name"] = HStr(meta["tag_name"])
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_k07_n1_str_subclass_dict_key_refused(tmp_path):
    """N07: a str subclass used as a dictionary KEY is refused —
    keys must be exact built-in strings."""
    scn = _single()
    log = []
    _, _, _, HStr, _, _ = _spy_classes(log)
    meta = copy.deepcopy(scn["meta"])
    key = HStr("tag_name")
    meta[key] = meta.pop("tag_name")
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_k08_n1_int_subclass_refused(tmp_path):
    """N08: an int subclass used as a scalar value is refused before
    comparison or conversion hooks can run."""
    scn = _single()
    log = []
    _, _, _, _, HInt, _ = _spy_classes(log)
    meta = copy.deepcopy(scn["meta"])
    meta["release_id"] = HInt(meta["release_id"])
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_k09_n1_float_subclass_refused(tmp_path):
    """N09: a float subclass used as a scalar value is refused."""
    scn = _single()
    log = []
    _, _, _, _, _, HFloat = _spy_classes(log)
    meta = copy.deepcopy(scn["meta"])
    meta["assets"] = [HFloat(1.5)]
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_k10_n1_original_copy_substitution_prevented(tmp_path):
    """N10: the ORIGINAL end-to-end F2 mechanism — a caller selection
    subclass whose __deepcopy__ substitutes runtime:False ->
    runtime:True — is refused at validating through the public
    integrate() entry point; the hook is never invoked."""
    scn = _single()
    calls = []

    class Subst(dict):
        def __deepcopy__(self, memo):
            calls.append("copy_hook")
            return {"runtime": True}

    tcalls = []

    def transport(url):
        tcalls.append(url)
        return iter([b""])
    res = _integrate(scn, tmp_path, selection=Subst({"runtime": False}),
                     authority=_auth(scn, ["runtime"]),
                     transport=transport)
    _assert_clean_refusal(res, tmp_path, "selection_unsupported")
    assert calls == []               # copying hook never invoked
    assert tcalls == []              # no transport callback
    # no synthetic publication anywhere under the roots
    assert not (tmp_path / "gens").exists()


def test_k11_n1_supported_exact_builtins_accepted(tmp_path):
    """N11: every supported exact built-in type passes the bounded
    walk and the genuine operation completes."""
    scn = _single()
    structure = {"d": {"k": [1, ("t",)], "s": "x", "b": True,
                         "i": -(1 << 63), "f": 1.5, "n": None},
                 "empty": {}}
    reason, _ = rint._bounded_structure(structure)
    assert reason == "ok"
    res = _integrate(scn, tmp_path)          # exact-built-in inputs
    assert res["ok"], res["refusals"]


def test_k12_n1_genuine_success_unchanged_context(tmp_path):
    """N12: genuine acquisition-to-installation still completes with
    the unchanged validated context after exact-type enforcement."""
    scn = _single()
    res = _integrate(scn, tmp_path)
    assert res["ok"], res["refusals"]
    assert res["acquisition"]["state"] == "completed"
    assert res["installation"]["state"] == "published"
    assert res["installation"]["publication"]["state"] == "committed"
    assert res["synthetic_publication"] == "committed"
    assert _decls(res) == EXPECTED_DECLS


def test_k13_n1_dict_subclass_reference_refused(tmp_path):
    """N2/ref-entry: a dict subclass reference is refused BEFORE the
    reference foundation can invoke .get()/items()/strip() on it —
    custody is established on the caller's input first."""
    scn = _single()
    log = []
    HDict, _, _, _, _, _ = _spy_classes(log)
    ref = HDict(copy.deepcopy(scn["ref"]))
    res = _integrate(scn, tmp_path, ref=ref)
    _assert_clean_refusal(res, tmp_path, "reference_unsupported")
    assert log == []


def test_k14_n1_nested_subclass_in_reference_refused(tmp_path):
    """N2/nested: a dict or str subclass nested inside the reference
    (release block or scalar field) is refused before foundation
    normalization can reach it."""
    scn = _single()
    log = []
    HDict, _, _, HStr, _, _ = _spy_classes(log)
    ref = copy.deepcopy(scn["ref"])
    ref["release"] = HDict(ref["release"])
    res = _integrate(scn, tmp_path / "a", ref=ref)
    _assert_clean_refusal(res, tmp_path / "a", "reference_unsupported")
    ref2 = copy.deepcopy(scn["ref"])
    ref2["runtime_key"] = HStr(ref2["runtime_key"])
    res2 = _integrate(scn, tmp_path / "b", ref=ref2)
    _assert_clean_refusal(res2, tmp_path / "b", "reference_unsupported")
    assert log == []


def test_k15_n1_subclass_key_in_reference_refused(tmp_path):
    """N2/keys: a str subclass used as a key inside the reference is
    refused before normalization reads it."""
    scn = _single()
    log = []
    _, _, _, HStr, _, _ = _spy_classes(log)
    ref = copy.deepcopy(scn["ref"])
    rel = dict(ref["release"])
    rel[HStr("tag")] = rel.pop("tag")
    ref["release"] = rel
    res = _integrate(scn, tmp_path, ref=ref)
    _assert_clean_refusal(res, tmp_path, "reference_unsupported")
    assert log == []


# ----------------------------------------------------------- Group L
# Q1: exact-identity type admission — a custom metaclass __eq__ must
# never execute, and equality-admitted objects can never reach
# traversal/copy dispatch. Q3: unpaired surrogates get a controlled
# `*_unsupported` refusal instead of an escaping UnicodeEncodeError.

def _eq_object(log, *, eq_raises=False, stateful_items=None):
    """Arbitrary object (NOT a builtin subclass) admitted only through
    equality: its custom metaclass defines __eq__/__hash__ matching
    `list`, which the former `type(node) in (list, tuple)` membership
    check would invoke — and which deepcopy's own dispatch table would
    honour. Every overridable hook appends to `log`; construction is
    completed before the caller resets the log, so an empty log after
    integrate proves zero caller-hook execution."""
    class Meta(type):
        def __eq__(cls, other):
            log.append("meta.__eq__")
            if eq_raises:
                raise RuntimeError("metaclass __eq__ executed")
            return True

        def __hash__(cls):
            log.append("meta.__hash__")
            return hash(list)

    W = Meta("AdmittedByEquality", (), {})
    W.__len__ = lambda s: (log.append("__len__"), 0)[1]
    state = {"n": 0}

    def _iter(s):
        log.append("__iter__")
        state["n"] += 1
        if stateful_items is not None:
            return iter(stateful_items[0 if state["n"] == 1 else 1])
        return iter(())
    W.__iter__ = _iter
    W.__getitem__ = lambda s, k: (log.append("__getitem__"), 0)[1]
    W.items = lambda s: (log.append("items"), iter(()))[1]
    W.get = lambda s, *a: (log.append("get"), None)[1]
    W.encode = lambda s, *a: (log.append("encode"), b"")[1]
    W.__deepcopy__ = lambda s, memo: (log.append("__deepcopy__"), True)[1]
    W.__reduce_ex__ = lambda s, p: (log.append("__reduce_ex__"),
                                  (str, ("x",)))[1]
    return W()


def test_l01_q1_eq_admission_selection_refused(tmp_path):
    """L01: a metaclass-equality object at the selection root is
    refused as unsupported — meta.__eq__/__hash__ and every instance
    hook stay unexecuted."""
    scn = _single()
    log = []
    calls = []

    def transport(url):
        calls.append(url)
        return iter([b""])
    res = _integrate(scn, tmp_path,
                     selection={"runtime": _eq_object(log)},
                     authority=_auth(scn, ["runtime"]),
                     transport=transport)
    _assert_clean_refusal(res, tmp_path, "selection_unsupported")
    assert log == []
    assert calls == []


def test_l02_q1_eq_admission_metadata_refused(tmp_path):
    """L02: metaclass-equality object as the whole release-metadata
    input is refused before any hook can run."""
    scn = _single()
    log = []
    res = _integrate(scn, tmp_path, meta=_eq_object(log))
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_l03_q1_eq_admission_nested_metadata_refused(tmp_path):
    """L03: metaclass-equality object nested inside valid metadata
    assets is refused by the same identity dispatch."""
    scn = _single()
    log = []
    meta = copy.deepcopy(scn["meta"])
    meta["assets"] = [_eq_object(log)]
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_l04_q1_eq_admission_reference_root_refused(tmp_path):
    """L04: metaclass-equality object at the reference root is refused
    by the structural pre-walk before the reference foundation can
    read it."""
    scn = _single()
    log = []
    res = _integrate(scn, tmp_path, ref=_eq_object(log))
    _assert_clean_refusal(res, tmp_path, "reference_unsupported")
    assert log == []


def test_l05_q1_eq_admission_nested_reference_refused(tmp_path):
    """L05: metaclass-equality object nested inside a valid reference
    release block is refused before normalization reaches it."""
    scn = _single()
    log = []
    ref = copy.deepcopy(scn["ref"])
    ref["release"]["tag"] = _eq_object(log)
    res = _integrate(scn, tmp_path, ref=ref)
    _assert_clean_refusal(res, tmp_path, "reference_unsupported")
    assert log == []


def test_l06_q1_raising_metaclass_eq_never_executes(tmp_path):
    """L06: a metaclass __eq__ that RAISES must never run at all —
    identity dispatch cannot invoke it, so refusal stays controlled."""
    scn = _single()
    log = []
    res = _integrate(scn, tmp_path,
                     selection={"runtime": _eq_object(log,
                                                    eq_raises=True)},
                     authority=_auth(scn, ["runtime"]))
    _assert_clean_refusal(res, tmp_path, "selection_unsupported")
    assert log == []


def test_l07_q1_deepcopy_dispatch_substitution_prevented(tmp_path):
    """L07: the demonstrated copy-dispatch hijack (metaclass __hash__/
    __eq__ steering _deepcopy_dispatch toward _deepcopy_list) is
    prevented — the object is refused at validating before copy
    machinery is ever reached."""
    scn = _single()
    log = []
    res = _integrate(scn, tmp_path,
                     selection={"runtime": _eq_object(log)},
                     authority=_auth(scn, ["runtime"]))
    _assert_clean_refusal(res, tmp_path, "selection_unsupported")
    assert log == []


def test_l08_q1_stateful_traversal_substitution_prevented(tmp_path):
    """L08: the demonstrated stateful-iteration mechanism (benign
    content at validation, hostile content at copy) is refused at
    validating — validation and snapshot can no longer diverge."""
    scn = _single()
    log = []
    benign = dict(scn["meta"]["assets"][0])
    hostile = dict(benign)
    hostile["name"] = "SUBSTITUTED-asset.bin"
    meta = copy.deepcopy(scn["meta"])
    meta["assets"] = [_eq_object(log, stateful_items=[[benign],
                                                    [hostile]])]
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")
    assert log == []


def test_l09_q3_surrogate_reference_value_refused(tmp_path):
    """L09: an unpaired surrogate in a reference string value is a
    controlled refusal, not an escaping UnicodeEncodeError."""
    scn = _single()
    ref = copy.deepcopy(scn["ref"])
    ref["release"]["tag"] = "v1\ud800"
    res = _integrate(scn, tmp_path, ref=ref)
    _assert_clean_refusal(res, tmp_path, "reference_unsupported")


def test_l10_q3_surrogate_selection_value_refused(tmp_path):
    """L10: unpaired surrogate in a selection value refused at
    validating."""
    scn = _single()
    res = _integrate(scn, tmp_path,
                     selection={"runtime": "r\ud800"},
                     authority=_auth(scn, ["runtime"]))
    _assert_clean_refusal(res, tmp_path, "selection_unsupported")


def test_l11_q3_surrogate_metadata_value_refused(tmp_path):
    """L11: unpaired surrogate in a release-metadata string value
    refused at validating."""
    scn = _single()
    meta = copy.deepcopy(scn["meta"])
    meta["tag_name"] = "v1\ud800"
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")


def test_l12_q3_surrogate_dict_key_refused(tmp_path):
    """L12: unpaired surrogate used as a dictionary key refused at
    validating — keys flow through the same strict encode path."""
    scn = _single()
    res = _integrate(scn, tmp_path,
                     selection={"run\ud800time": True},
                     authority=_auth(scn, ["runtime"]))
    _assert_clean_refusal(res, tmp_path, "selection_unsupported")


def test_l13_q3_nested_surrogate_refused(tmp_path):
    """L13: an unpaired surrogate nested inside a list-of-dicts
    metadata field refused at validating."""
    scn = _single()
    meta = copy.deepcopy(scn["meta"])
    meta["assets"][0]["name"] = "runtime\ud800.zip"
    res = _integrate(scn, tmp_path, meta=meta)
    _assert_clean_refusal(res, tmp_path, "release_metadata_unsupported")


def test_l14_q3_valid_multibyte_unicode_accepted(tmp_path):
    """L14: valid multibyte UTF-8 content remains fully supported —
    a scenario built consistently with a multibyte member name flows
    through the strict encode accounting, normalization, acquisition
    and installation to committed publication."""
    scn = _single(member_name="sd-🎮.exe")
    res = _integrate(scn, tmp_path)
    assert res["ok"] is True
    assert res["state"] == "published"
    assert res["synthetic_publication"] == "committed"


def test_l15_genuine_integration_unchanged(tmp_path):
    """L15: genuine acquisition-to-installation through the corrected
    coordinator still succeeds end-to-end."""
    scn = _single()
    res = _integrate(scn, tmp_path)
    assert res["ok"] is True
    assert res["state"] == "published"
    assert res["synthetic_publication"] == "committed"
    assert _decls(res) == EXPECTED_DECLS
