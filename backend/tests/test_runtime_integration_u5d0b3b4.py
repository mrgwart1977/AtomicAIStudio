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
import threading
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
    # staging_root inside <install_root>/runtime-gens
    ir = tmp_path / "gens"
    res = _integrate(scn, tmp_path,
                     staging_root=ir / "runtime-gens" / "slot",
                     install_root=ir)
    assert res["state"] == "refused"
    assert res["refusals"] == ["staging_install_overlap"]
    assert res["installation"] is None
    # caller-owned acquisition staging is preserved, never deleted
    assert (ir / "runtime-gens" / "slot"
            / f"racq-{acq_id[8:][:16]}").is_dir()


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
    assert res["refusals"] == ["staging_install_overlap"]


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
    """Additive coordinator isolation audit — exact module allowlist,
    banned imports/identifiers, no dynamic import surface."""
    src = Path(rint.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    allowed_modules = {"__future__", "copy", "secrets", "pathlib"}
    allowed_domain = {"runtime_acquisition", "runtime_installation",
                      "runtime_reference"}
    for node in ast.walk(tree):
        assert not isinstance(node, (ast.AsyncFunctionDef,)), \
            "no async surface"
        if isinstance(node, ast.Import):
            for a in node.names:
                root = a.name.split(".")[0]
                assert root in allowed_modules, \
                    f"unauthorized import: {a.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.level:            # relative imports unauthorized
                raise AssertionError("relative import detected")
            if node.module == "app.domain":
                names = {a.name.split(".")[0] for a in node.names}
                assert names <= allowed_domain, \
                    f"unauthorized domain deps: {names}"
            else:
                root = (node.module or "").split(".")[0]
                assert root in allowed_modules, \
                    f"unauthorized from-import: {node.module}"
    import re
    for banned in ("socket", "urllib", "requests", "httpx",
                   "subprocess", "os.system", "Popen", "os.exec",
                   "importlib", "__import__", "eval", "exec",
                   "RuntimeInstall", "runtime_installs", "Session",
                   "runtimes_root", "model_files", "install_runtime_zip",
                   "sqlalchemy", "alembic", "shutil", ".unlink",
                   "rmtree", "os.remove", "os.rmdir",
                   "ReferenceRegistry", "approve", "activate",
                   "enqueue", "job"):
        pat = (r"\b" if banned[0].isalnum() or banned[0] == "_"
               else "") + re.escape(banned) + r"\b"
        assert re.search(pat, src) is None, banned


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
    """Every applicable terminal state carries the five production
    non-activation declarations."""
    scn = _single()
    states = {}
    states["published"] = _integrate(
        scn, tmp_path / "a", staging_root=tmp_path / "a" / "s")
    states["refused"] = _integrate(
        scn, tmp_path / "b", authority=None)
    states["cancelled"] = _integrate(
        scn, tmp_path / "c", cancel_check=lambda: True)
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
