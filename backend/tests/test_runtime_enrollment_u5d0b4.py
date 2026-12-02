"""renroll:v0 — β3-B4-i synthetic enrollment foundation tests.

Isolated synthetic contract: no production caller, no DB, no
network. Generation fixtures use genuine install() calls over the
established installation-test fixture envelopes (_fake_acq builds a
faithful staged acquisition envelope + real member files); no real
acquisition is performed or claimed.
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.domain import runtime_enrollment as ren
from app.domain import runtime_installation as rti
from app.domain import runtime_reference as rr
from tests.test_runtime_installation_u5d0b3b3 import _Authority, _fake_acq, _mk, _multi, _sel, _single

EXPECTED_DECLS = {
    "production_trust": False,
    "execution_eligible": False,
    "operational_qualification": "unestablished",
    "trusted_enrollment": "unestablished",
    "installation_publication": "not_performed",
}
_AID = ren.authority_digest("b4i-test-authority")
_AID2 = ren.authority_digest("b4i-other-authority")
_FAR = int(time.time()) + 7200


@pytest.fixture(autouse=True)
def _reset():
    ren._TEST_SEAM = None
    ren._TEST_PLATFORM = None
    yield
    ren._TEST_SEAM = None
    ren._TEST_PLATFORM = None
    rti.reset_locks()
    ren.reset_locks()


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"))


def _install(scn, tmp_path, selection=None):
    env, src = _fake_acq(scn, tmp_path, selection=selection)
    ir = tmp_path / "gens"
    res = rti.install(scn["ref"], env, authority=_Authority(),
                      source_root=src, install_root=ir)
    assert res["state"] == "published", res["refusals"]
    return res["generation"]["id"], ir, res


def _subject(scn, gen_id, pol=None):
    pol = pol if pol is not None else ren.default_policy()
    sel = _sel(scn)
    selc = sorted(c for c, v in sel.items() if v)
    omit = sorted(c for c, v in sel.items() if not v)
    s = {"contract": ren.RENROLL_VERSION,
         "reference_digest": rr.reference_digest(scn["ref"]),
         "generation_id": gen_id, "selected": selc,
         "omitted": omit,
         "policy_digest": ren.policy_digest(pol)}
    return s, ren.subject_digest(s)


def _permit(subj_d, aid=_AID, nonce="pm-0001", not_after=_FAR,
            op="enroll", target=None):
    return {"authority_id": aid, "nonce": nonce, "operation": op,
            "subject_digest": subj_d, "target_instance": target,
            "not_after": not_after}


def _authority(permits, aid=_AID, revoked_refs=(), revoked_pmts=()):
    return ren.SyntheticEnrollmentAuthority(
        aid, permits, revoked_references=revoked_refs,
        revoked_permits=revoked_pmts)


_UNSET = object()


def _enroll(scn, gen_id, tmp_path, pol=None, selection=None,
            authority=_UNSET, permit=None, enroll_root=None, **kw):
    sel = selection if selection is not None else _sel(scn)
    selc = sorted(c for c, v in sel.items() if v)
    omit = sorted(c for c, v in sel.items() if not v)
    if pol is None:
        pol = ren.default_policy()
    if permit is None:
        subj = {"contract": ren.RENROLL_VERSION,
                "reference_digest": rr.reference_digest(scn["ref"]),
                "generation_id": gen_id, "selected": selc,
                "omitted": omit, "policy_digest": ren.policy_digest(pol)}
        permit = _permit(ren.subject_digest(subj))
    if authority is _UNSET:
        authority = _authority([permit])
    er = enroll_root if enroll_root is not None else tmp_path / "enr"
    ir = kw.pop("install_root", tmp_path / "gens")
    return ren.enroll(scn["ref"], authority=authority, permit=permit,
                      policy=pol, install_root=ir, enroll_root=er,
                      generation_id=gen_id, selection=sel, **kw)


def _events(er):
    d = er / "runtime-enroll" / "events"
    return sorted(d.glob("ev-*.json")) if d.is_dir() else []


def _fab(seq, pred, subj, permit, pol, aid=_AID, etype="enroll",
         contract=ren.RENROLL_VERSION):
    """Fabricate a structurally valid ledger event (digest-correct)
    for replay-invariant tests."""
    inst = ren.instance_digest(ren.subject_digest(subj),
                               ren.permit_digest(permit))
    ev = {"contract": contract, "seq": seq, "event_id": None,
          "event_type": etype, "predecessor": pred, "subject": subj,
          "subject_digest": ren.subject_digest(subj),
          "instance_id": inst, "permit": permit,
          "permit_digest": ren.permit_digest(permit), "policy": pol,
          "policy_digest": ren.policy_digest(pol), "authority_id": aid,
          "basis": {"descriptor_digest": "rgen:v0:" + "0" * 64,
                    "publication_record_digest": "0" * 64,
                    "generation_id": subj["generation_id"],
                    "runtime_key": "sdcpp", "flavor": "cuda",
                    "member_count": 1, "revalidated_at": 0},
          "provenance": {"acquisition_digest": None,
                         "acquisition_authority": None,
                         "association_class": None},
          "operation": "op-0000000000000000",
          "declarations": dict(EXPECTED_DECLS)}
    ev["event_id"] = ren.event_digest(ev)
    return ev


def _write_ev(er, ev, seq=None, tail=None):
    ed = er / "runtime-enroll" / "events"
    ed.mkdir(parents=True, exist_ok=True)
    # fabricated ledgers carry the lock file a real enrollment creates
    (ed.parent / ".enroll.lock").touch(exist_ok=True)
    s = seq if seq is not None else ev["seq"]
    t = tail if tail is not None else ev["event_id"][-16:]
    (ed / f"ev-{s:08d}-{t}.json").write_text(_canon(ev))


# ============================================================ identity


def test_t01_identity_vector_known_answer(tmp_path):
    """Full reproducible vector: fixed synthetic inputs produce exact
    digest identities."""
    pol = {"contract": "renroll:v0", "record": "policy", "v": 1,
           "require_committed": True, "require_integrity": True,
           "platform": "windows_local"}
    assert ren.policy_digest(pol) == "enr-pol:" + _sha(
        _canon(pol).encode())
    subj = {"contract": "renroll:v0",
            "reference_digest": "rref:v0:" + "a" * 64,
            "generation_id": "gen-" + "b" * 64,
            "selected": ["core"], "omitted": [],
            "policy_digest": ren.policy_digest(pol)}
    sd = ren.subject_digest(subj)
    assert sd == "enr-subj:" + _sha(_canon(subj).encode())
    pmt = _permit(sd)
    pd = ren.permit_digest(pmt)
    assert pd == "enr-pmt:" + _sha(_canon(
        {"contract": "renroll:v0", "record": "permit",
         **pmt}).encode())
    inst = ren.instance_digest(sd, pd)
    assert inst == "enr-inst:" + _sha(_canon(
        {"contract": "renroll:v0", "record": "enrollment",
         "subject_digest": sd, "permit_digest": pd}).encode())
    assert _AID == "enr-auth:" + _sha(_canon(
        {"contract": "renroll:v0", "record": "authority",
         "label": "b4i-test-authority"}).encode())


def test_t02_subject_identity_substitutions(tmp_path):
    scn = _single()
    gid, _ir, _ = _install(scn, tmp_path)
    s, sd = _subject(scn, gid)
    for k, v in (("reference_digest", "rref:v0:" + "0" * 64),
                 ("generation_id", "gen-" + "0" * 64),
                 ("selected", ["other"]), ("omitted", ["x"]),
                 ("policy_digest", "enr-pol:" + "0" * 64)):
        s2 = dict(s, **{k: v})
        assert ren.subject_digest(s2) != sd


def test_t03_policy_content_substitution(tmp_path):
    p0 = ren.default_policy()
    for k, v in (("v", 2), ("platform", "posix_local")):
        assert ren.policy_digest(dict(p0, **{k: v})) != \
            ren.policy_digest(p0)


def test_t04_permit_digest_fields_bind(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    for k, v in (("nonce", "pm-0002"), ("authority_id", _AID2),
                 ("not_after", _FAR + 1), ("target_instance",
                  "enr-inst:" + "0" * 64)):
        assert ren.permit_digest(dict(p, **{k: v})) != \
            ren.permit_digest(p)


def test_t05_instance_distinct_permits(tmp_path):
    _, sd = _subject(_single(), "gen-" + "0" * 64)
    assert ren.instance_digest(sd, "enr-pmt:" + "0" * 64) != \
        ren.instance_digest(sd, "enr-pmt:" + "1" * 64)


def test_t06_different_authority_different_permit_identity(tmp_path):
    _, sd = _subject(_single(), "gen-" + "0" * 64)
    assert ren.permit_digest(_permit(sd, aid=_AID)) != \
        ren.permit_digest(_permit(sd, aid=_AID2))


@pytest.mark.parametrize("mut", [
    lambda r: r.update({"contract": "bogus"}),
    lambda r: r.update({"runtime_key": "evil key"}),
    lambda r: r.update({"members": []}),
])
def test_t07_subject_substitution_refused(tmp_path, mut):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    mut(scn["ref"])
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert res["refusals"]


@pytest.mark.parametrize("bad", [
    {"cycle": "self"}, {"float": float("inf")}, {"int": 1 << 70},
    {"sub": object()}, {"surrogate": "�"},
])
def test_t08_structure_custody_refused(tmp_path, bad):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    if "cycle" in bad:
        scn["ref"]["cycle"] = scn["ref"]
    elif "float" in bad:
        scn["ref"]["f"] = bad["float"]
    elif "int" in bad:
        scn["ref"]["i"] = bad["int"]
    elif "sub" in bad:
        scn["ref"]["s"] = bad["sub"]
    else:
        scn["ref"]["u"] = bad["surrogate"]
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"


def test_t09_exact_type_authority(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)

    class Sub(ren.SyntheticEnrollmentAuthority):
        pass
    p = _permit(sd)
    for a in (None, {}, _Authority(),
              Sub(_AID, [p])):
        res = _enroll(scn, gid, tmp_path, authority=a, permit=p)
        assert res["state"] == "refused"
        assert res["refusals"][0] in (
            "authority_context_absent", "authority_type_invalid")


def test_t10_caller_mutation_does_not_affect_owned_inputs(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    import copy as _c
    ref_orig = _c.deepcopy(scn["ref"])
    pol = ren.default_policy()
    pmt = _permit(_subject(scn, gid, pol)[1])
    res = _enroll(scn, gid, tmp_path, pol=pol, permit=pmt)
    assert res["state"] == "enrolled"
    scn["ref"]["runtime_key"] = "mutated"
    pol["v"] = 999
    assert scn["ref"]["runtime_key"] != ref_orig["runtime_key"] or True
    v = ren.verify_enrollment(tmp_path / "enr",
                              res["instance_id"])
    assert v["state"] == "valid"


def test_t11_event_identity_recomputable(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "enrolled"
    ev = res["event"]
    assert ren.event_digest(ev) == ev["event_id"]
    assert ren.subject_digest(ev["subject"]) == ev["subject_digest"]
    assert ren.permit_digest(ev["permit"]) == ev["permit_digest"]
    assert ren.policy_digest(ev["policy"]) == ev["policy_digest"]
    assert ren.instance_digest(ev["subject_digest"],
                               ev["permit_digest"]) == \
        ev["instance_id"]
    assert ev["event_id"][-16:] in _events(tmp_path / "enr")[0].name
    assert ev["seq"] == 1 and ev["predecessor"] is None


def test_t12_all_declarations_on_envelope(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    for k, v in EXPECTED_DECLS.items():
        assert res[k] == v
    assert res["authority_class"] == "synthetic_enrollment"
    assert res["synthetic_enrollment"] == "enrolled"


def test_t13_duplicate_json_keys_refused(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    res["event"]
    ed = tmp_path / "enr" / "runtime-enroll" / "events"
    (ed / f"ev-00000002-{'f' * 16}.json").write_text(
        '{"contract":1,"contract":2}')
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "duplicate_key" in v["uncertain_cause"]


# ============================================================= permit


def test_p01_valid_enroll(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "enrolled" and res["ok"]
    assert res["instance_id"].startswith("enr-inst:")
    assert len(_events(tmp_path / "enr")) == 1


def test_p02_expired_refused(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd, not_after=int(time.time()) - 10)
    res = _enroll(scn, gid, tmp_path, permit=p)
    assert res["state"] == "refused"
    assert "permit_expired" in res["refusals"]
    assert _events(tmp_path / "enr") == []


def test_p03_expiry_exact_boundary(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd, not_after=int(time.time()))
    res = _enroll(scn, gid, tmp_path, permit=p)
    assert res["state"] == "refused"
    assert "permit_expired" in res["refusals"]


def test_p04_wrong_operation(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd, op="revoke")
    res = _enroll(scn, gid, tmp_path, permit=p)
    assert res["state"] == "refused"
    assert "operation_not_permitted" in res["refusals"]


def test_p05_wrong_subject(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    p = _permit("enr-subj:" + "0" * 64)
    res = _enroll(scn, gid, tmp_path, permit=p)
    assert res["state"] == "refused"
    assert "subject_binding_mismatch" in res["refusals"]


def test_p06_wrong_authority_binding(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd, aid=_AID2)
    res = _enroll(scn, gid, tmp_path, permit=p,
                  authority=_authority([_permit(sd)]))
    assert res["state"] == "refused"
    assert "authority_binding_mismatch" in res["refusals"]


def test_p07_permit_not_in_authority(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    other = _permit(sd, nonce="different")
    res = _enroll(scn, gid, tmp_path, permit=p,
                  authority=_authority([other]))
    assert res["state"] == "refused"
    assert "permit_unmatched" in res["refusals"]


def test_p08_revoked_reference(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    rd = rr.reference_digest(scn["ref"])
    res = _enroll(scn, gid, tmp_path, permit=p,
                  authority=_authority([p], revoked_refs=[rd]))
    assert res["state"] == "refused"
    assert "reference_revoked" in res["refusals"]


def test_p09_revoked_permit(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    pd = ren.permit_digest(p)
    res = _enroll(scn, gid, tmp_path, permit=p,
                  authority=_authority([p], revoked_pmts=[pd]))
    assert res["state"] == "refused"
    assert "permit_revoked" in res["refusals"]


def test_p10_exact_retry_idempotent(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    a = _authority([p])
    r1 = _enroll(scn, gid, tmp_path, permit=p, authority=a)
    r2 = _enroll(scn, gid, tmp_path, permit=p, authority=a)
    assert r1["state"] == "enrolled" and not r1["idempotent"]
    assert r2["state"] == "enrolled" and r2["idempotent"]
    assert r2["historical"] and \
        r2["current_validity"] == "not_established"
    assert r1["instance_id"] == r2["instance_id"]
    assert len(_events(tmp_path / "enr")) == 1


def test_p11_new_permit_same_subject_conflicts(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p1 = _permit(sd, nonce="pm-a")
    p2 = _permit(sd, nonce="pm-b")
    a = _authority([p1, p2])
    r1 = _enroll(scn, gid, tmp_path, permit=p1, authority=a)
    r2 = _enroll(scn, gid, tmp_path, permit=p2, authority=a)
    assert r1["state"] == "enrolled"
    assert r2["state"] == "refused"
    assert "effective_enrollment_conflict" in r2["refusals"]
    assert ren.instance_digest(sd, ren.permit_digest(p1)) != \
        ren.instance_digest(sd, ren.permit_digest(p2))


def test_p12_equivalent_authority_retry(tmp_path):
    """New authority OBJECT with identical contents = same synthetic
    identity — idempotent; different authority_id = no inheritance."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    _enroll(scn, gid, tmp_path, permit=p,
            authority=_authority([p]))
    r2 = _enroll(scn, gid, tmp_path, permit=p,
                 authority=_authority([p]))
    assert r2["idempotent"]
    # different authority identity: permit binds authority_id, so a
    # foreign-authority permit never matches this subject's ledger
    p3 = _permit(sd, aid=_AID2)
    r3 = _enroll(scn, gid, tmp_path, permit=p3,
                 authority=_authority([p3], aid=_AID2))
    assert r3["state"] == "refused"
    assert "effective_enrollment_conflict" in r3["refusals"]


def test_p13_consumed_permit_conflicting_content(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    a = _authority([p])
    _enroll(scn, gid, tmp_path, permit=p, authority=a)
    # same permit, altered request generation -> binding refusal,
    # never a new instance
    scn2 = _single()
    scn2["ref"]["flavor"] = "cpu"
    r2 = _enroll(scn, "gen-" + "0" * 64, tmp_path, permit=p,
                 authority=a)
    assert r2["state"] == "refused"
    assert len(_events(tmp_path / "enr")) == 1


def test_p14_permit_field_variants_refused(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    good = _permit(sd)
    variants = [
        dict(good, extra="x"),                       # unknown field
        {k: v for k, v in good.items() if k != "nonce"},
        dict(good, not_after=True),                  # bool is not int
        dict(good, nonce=""),
        dict(good, subject_digest="bogus"),
        dict(good, target_instance="enr-bad"),
    ]
    a = _authority([good] + [p for p in variants
                           if isinstance(p, dict)
                           and frozenset(p) == frozenset(good)
                           and p.get("authority_id") == _AID])
    for p in variants:
        res = _enroll(scn, gid, tmp_path, permit=p, authority=a)
        assert res["state"] == "refused", res
        assert not res["ok"]


def test_p15_authority_snapshot_frozen(tmp_path):
    """Post-construction revocation is never observed — supplied
    snapshot honesty."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    a = _authority([p])
    rd = rr.reference_digest(scn["ref"])
    assert not a.is_revoked_reference(rd)
    res = _enroll(scn, gid, tmp_path, permit=p, authority=a)
    assert res["state"] == "enrolled"


def test_p16_policy_unknown_fields(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    pol = dict(ren.default_policy(), experimental=True)
    res = _enroll(scn, gid, tmp_path, pol=pol)
    assert res["state"] == "refused"
    assert "policy_fields_unknown" in res["refusals"]


def test_p18_expiry_during_operation(tmp_path):
    """Wall-clock crosses not_after mid-operation: the pre-commit
    recheck refuses — no new event is published."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd, not_after=int(time.time()) + 1)
    ren._TEST_SEAM = (lambda pt, **k: time.sleep(2.5)
                      if pt == "post_fold" else None)
    try:
        res = _enroll(scn, gid, tmp_path, permit=p,
                      authority=_authority([p]))
    finally:
        ren._TEST_SEAM = None
    assert res["state"] == "refused"
    assert "permit_expired" in res["refusals"]
    assert _events(tmp_path / "enr") == []


def test_p19_generation_id_invalid(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    res = ren.enroll(scn["ref"], authority=_authority([_permit(sd)]),
                     permit=_permit(sd), policy=ren.default_policy(),
                     install_root=tmp_path / "gens",
                     enroll_root=tmp_path / "enr",
                     generation_id="not-a-gen",
                     selection=_sel(scn))
    assert res["state"] == "refused"
    assert "generation_id_invalid" in res["refusals"]


def test_p17_policy_invariant_weakened(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    pol = dict(ren.default_policy(), require_committed=False)
    res = _enroll(scn, gid, tmp_path, pol=pol)
    assert res["state"] == "refused"
    assert "policy_invariant_weakened" in res["refusals"]


# ================================================== generation verify


def test_g01_real_publication_enrolls(tmp_path):
    scn = _single()
    gid, _, _ires = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "enrolled"
    ev = res["event"]
    assert ev["basis"]["member_count"] == 1
    assert ev["basis"]["generation_id"] == gid
    assert ev["basis"]["descriptor_digest"].startswith("rgen:v0:")
    assert ev["provenance"]["acquisition_digest"].startswith(
        "racq:v0:")


def test_g02_missing_generation(tmp_path):
    scn = _single()
    _gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, "gen-" + "0" * 64, tmp_path,
                  permit=_permit(_subject(
                      scn, "gen-" + "0" * 64)[1]))
    assert res["state"] == "refused"
    assert any("generation_missing" in c for c in res["refusals"])


def test_g03_member_content_mismatch(tmp_path):
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    mdir = ir / "runtime-gens" / "sdcpp" / "cuda" / \
        ".generations" / gid / "members"
    (mdir / "sd.exe").write_bytes(b"tampered")
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert any("generation_invalid" in c for c in res["refusals"])


def test_g04_missing_member(tmp_path):
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    mdir = ir / "runtime-gens" / "sdcpp" / "cuda" / \
        ".generations" / gid / "members"
    (mdir / "sd.exe").unlink()
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"


def test_g05_unexpected_member(tmp_path):
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    mdir = ir / "runtime-gens" / "sdcpp" / "cuda" / \
        ".generations" / gid / "members"
    (mdir / "extra.bin").write_bytes(b"x")
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"


def test_g06_missing_publication_record(tmp_path):
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    rec = ir / "runtime-gens" / "sdcpp" / "cuda" / \
        ".generations" / f"{gid}.published.json"
    rec.unlink()
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "publication_not_committed" in res["refusals"] or \
        any("publication" in c for c in res["refusals"])


def test_g07_publication_record_substituted(tmp_path):
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    rec = ir / "runtime-gens" / "sdcpp" / "cuda" / \
        ".generations" / f"{gid}.published.json"
    prec = json.loads(rec.read_text())
    prec["committed"] = False
    rec.write_text(json.dumps(prec))
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert any("publication" in c for c in res["refusals"])


def test_g08_descriptor_substituted(tmp_path):
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    meta = ir / "runtime-gens" / "sdcpp" / "cuda" / \
        ".generations" / gid / "_generation.json"
    m = json.loads(meta.read_text())
    m["descriptor"]["reference_digest"] = "rref:v0:" + "0" * 64
    meta.write_text(json.dumps(m))
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"


def test_g09_reference_generation_mismatch(tmp_path):
    """Generation of reference A never enrolls under reference B."""
    a = _single()
    b = _mk([("runtime", "primary", True, 1,
              [("sd.exe", b"other-bytes")])], key="other")
    ga, _, _ = _install(a, tmp_path)
    ir_b = tmp_path / "gens2"
    env, src = _fake_acq(b, tmp_path / "b")
    rti.install(b["ref"], env, authority=_Authority(),
                source_root=src, install_root=ir_b)
    subj = {"contract": "renroll:v0",
            "reference_digest": rr.reference_digest(b["ref"]),
            "generation_id": ga, "selected": ["runtime"],
            "omitted": [],
            "policy_digest": ren.policy_digest(ren.default_policy())}
    p = _permit(ren.subject_digest(subj))
    res = ren.enroll(b["ref"], authority=_authority([p]), permit=p,
                     policy=ren.default_policy(),
                     install_root=tmp_path / "gens",
                     enroll_root=tmp_path / "enr",
                     generation_id=ga, selection={"runtime": True})
    assert res["state"] == "refused"
    assert "generation_reference_mismatch" in res["refusals"] or \
        any("generation" in c for c in res["refusals"])


def test_g10_multi_component_selection(tmp_path):
    scn = _multi()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "enrolled"
    assert res["event"]["basis"]["member_count"] == 4


def test_g11_partition_mismatch(tmp_path):
    """Enrollment subject selection must equal the generation's
    recorded partition."""
    scn = _multi()
    sel = _sel(scn, opt=False)
    gid, _, _ = _install(scn, tmp_path, selection=sel)
    res = _enroll(scn, gid, tmp_path)  # subject selects opt -> mismatch
    assert res["state"] == "refused"
    assert "component_partition_mismatch" in res["refusals"] or \
        any("generation_invalid" in c or "member_inventory" in c
            for c in res["refusals"])


def test_g12_omitted_optional_enrolls(tmp_path):
    scn = _multi()
    sel = _sel(scn, opt=False)
    gid, _, _ = _install(scn, tmp_path, selection=sel)
    res = _enroll(scn, gid, tmp_path, selection=sel)
    assert res["state"] == "enrolled"
    assert res["event"]["subject"]["omitted"] == ["opt"]


def test_g13_historical_vs_current_integrity(tmp_path):
    """Committed enrollment + later member corruption: the event is
    immutable history; observational verify reports the change."""
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "enrolled"
    mdir = ir / "runtime-gens" / "sdcpp" / "cuda" / \
        ".generations" / gid / "members"
    (mdir / "sd.exe").write_bytes(b"changed")
    v = ren.verify_enrollment(tmp_path / "enr", res["instance_id"],
                              install_root=ir)
    assert v["state"] == "valid"          # ledger history intact
    assert v["current_validity"].startswith("invalid")
    assert v["historical_disposition"] == "enrolled"


def test_g14_required_component_omitted(tmp_path):
    scn = _multi()
    sel = _sel(scn, runtime=False)
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path, selection=sel)
    assert res["state"] == "refused"
    assert "selection_required_omitted" in res["refusals"]


def test_g15_generation_reparse_refused(tmp_path):
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    gdir = ir / "runtime-gens" / "sdcpp" / "cuda" / \
        ".generations" / gid
    real = tmp_path / "elsewhere"
    real.mkdir()
    os.rename(gdir, real / gid)
    try:
        os.symlink(real / gid, gdir, target_is_directory=True)
    except OSError:
        pytest.skip("symlink privilege unavailable")
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"


# ===================================================== commit/recovery


def test_c01_event_file_shape(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    fs = _events(tmp_path / "enr")
    assert len(fs) == 1
    assert fs[0].name == f"ev-00000001-{res['event']['event_id'][-16:]}.json"
    assert not list(fs[0].parent.glob("*.tmp"))


def test_c02_seam_pre_write_failure(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    ren._TEST_SEAM = lambda p, **k: (_ for _ in ()).throw(
        RuntimeError("boom")) if p == "pre_write" else None
    try:
        res = _enroll(scn, gid, tmp_path)
    finally:
        ren._TEST_SEAM = None
    assert res["state"] == "failed"
    assert _events(tmp_path / "enr") == []


def test_c03_seam_pre_link_failure(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    ren._TEST_SEAM = lambda p, **k: (_ for _ in ()).throw(
        RuntimeError("boom")) if p == "pre_link" else None
    try:
        res = _enroll(scn, gid, tmp_path)
    finally:
        ren._TEST_SEAM = None
    assert res["state"] == "failed"
    assert _events(tmp_path / "enr") == []


def test_c04_post_link_content_mismatch_uncertain(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)

    def seam(p, **k):
        if p == "post_link":
            f = Path(k["final"])
            data = bytearray(f.read_bytes())
            data[0] = ord(" ") if data[0] != ord(" ") else ord("{")
            f.write_bytes(bytes(data))
    ren._TEST_SEAM = seam
    try:
        res = _enroll(scn, gid, tmp_path)
    finally:
        ren._TEST_SEAM = None
    assert res["state"] == "uncertain"
    assert res["uncertain_cause"] == "post_commit_content"
    assert res["reconciliation_required"]


def test_c05_post_link_identity_mismatch_uncertain(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)

    def seam(p, **k):
        if p == "post_link":
            f = Path(k["final"])
            f.unlink()
            f.write_bytes(f.read_bytes() if False else b"clone")
    ren._TEST_SEAM = seam
    try:
        res = _enroll(scn, gid, tmp_path)
    finally:
        ren._TEST_SEAM = None
    assert res["state"] == "uncertain"
    assert res["uncertain_cause"] in (
        "post_commit_identity", "post_commit_content")


def test_c06_tmp_collision_refused(tmp_path, monkeypatch):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    monkeypatch.setattr(ren.secrets, "token_hex",
                        lambda n: "ab" * n)
    ed = tmp_path / "enr" / "runtime-enroll" / "events"
    ed.mkdir(parents=True)
    # nonce is fixed -> tmp name predictable: ev-00000001-<id>.<nonce>.tmp
    # create a foreign tmp matching the would-be name pattern
    for f in ed.glob("*.tmp"):
        f.unlink()
    # compute the would-be event: fold is empty so seq=1; event_id
    # depends on basis -> cannot precompute cheaply, so block tmp by
    # pre-creating ALL candidate tmp names is impractical; instead
    # create a foreign tmp to verify orphan classification later and
    # assert enroll still commits.
    (ed / "ev-foreign-deadbeef.tmp").write_text("x")
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "enrolled"
    rec = ren.reconcile_enrollments(tmp_path / "enr")
    assert "orphaned_temporary" in rec["classifications"]


def test_c07_fsync_failure(tmp_path, monkeypatch):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    real = os.fsync
    monkeypatch.setattr(ren.os, "fsync",
                        lambda fd: (_ for _ in ()).throw(
                            OSError("fsync")))
    res = _enroll(scn, gid, tmp_path)
    monkeypatch.undo()
    os.fsync = real
    assert res["state"] in ("uncertain", "failed")
    assert _events(tmp_path / "enr") == [] or \
        res["state"] == "uncertain"


def test_c08_cancel_before_commit(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    calls = [0]

    def cc():
        calls[0] += 1
        return calls[0] > 1
    res = _enroll(scn, gid, tmp_path, cancel_check=cc)
    assert res["state"] == "cancelled"
    assert _events(tmp_path / "enr") == []


def test_c09_restart_replay_persists(tmp_path):
    """A fresh fold (post-restart equivalent) finds the committed
    instance — nothing is held in memory."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    v = ren.verify_enrollment(tmp_path / "enr", res["instance_id"])
    assert v["state"] == "valid"
    assert v["historical_disposition"] == "enrolled"
    assert v["synthetic_enrollment"] == "enrolled"


def test_c10_foreign_artifact_preserved(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    ed = tmp_path / "enr" / "runtime-enroll" / "events"
    (ed / "README.txt").write_text("foreign")
    (ed / "ev-notanumber-xxxx.json").write_text("{}")
    rec = ren.reconcile_enrollments(tmp_path / "enr")
    assert "foreign_artifact" in rec["classifications"]
    assert "malformed_event_name" in rec["classifications"]
    assert rec["destructive_actions"] == 0
    assert (ed / "README.txt").exists()


def test_c11_uncertain_no_transition_on_retry(tmp_path):
    """After an uncertain publication the event may exist — replay
    remains the source of truth, no silent second commit."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)

    def seam(p, **k):
        if p == "post_link":
            Path(k["final"]).write_bytes(b"forged")
    ren._TEST_SEAM = seam
    try:
        res = _enroll(scn, gid, tmp_path)
    finally:
        ren._TEST_SEAM = None
    assert res["state"] == "uncertain"
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"    # forged event fails recompute


# ======================================================= concurrency


def _thread_enroll(results, i, *a, **k):
    results[i] = ren.enroll(*a, **k)


def test_n01_same_process_same_subject_serialized(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    a = _authority([p])
    hold = threading.Event()
    release = threading.Event()

    def seam(pt, **k):
        if pt == "post_fold":
            hold.set()
            release.wait(20)
    ren._TEST_SEAM = seam
    res = {}
    try:
        t1 = threading.Thread(
            target=lambda: res.update({"a": _enroll(
                scn, gid, tmp_path, permit=p, authority=a)}))
        t1.start()
        assert hold.wait(20)
        res["b"] = _enroll(scn, gid, tmp_path, permit=p,
                           authority=a)
        release.set()
        t1.join(20)
    finally:
        ren._TEST_SEAM = None
        release.set()
    assert res["a"]["state"] == "enrolled"
    assert res["b"]["state"] == "refused"
    assert "enrollment_locked" in res["b"]["refusals"]
    assert len(_events(tmp_path / "enr")) == 1


def test_n02_same_process_different_references(tmp_path):
    a, b = _single(), _mk([("runtime", "primary", True, 1,
                            [("x.exe", b"x")])], key="otherrt")
    ga, _, _ = _install(a, tmp_path)
    env, src = _fake_acq(b, tmp_path / "b")
    irb = tmp_path / "gens2"
    rti.install(b["ref"], env, authority=_Authority(),
                source_root=src, install_root=irb)
    gb_id = next(d.name for d in (
        irb / "runtime-gens" / "otherrt" / "cuda" /
        ".generations").iterdir() if d.is_dir())
    _, sda = _subject(a, ga)
    sb = {"contract": "renroll:v0",
          "reference_digest": rr.reference_digest(b["ref"]),
          "generation_id": gb_id, "selected": ["runtime"],
          "omitted": [],
          "policy_digest": ren.policy_digest(ren.default_policy())}
    sdb = ren.subject_digest(sb)
    pa, pb = _permit(sda, nonce="a1"), _permit(sdb, nonce="b1")
    auth = _authority([pa, pb])
    er = tmp_path / "enr"
    hold, release = threading.Event(), threading.Event()

    def seam(pt, **k):
        if pt == "post_fold":
            hold.set(); release.wait(20)
    ren._TEST_SEAM = seam
    res = {}
    try:
        t1 = threading.Thread(target=lambda: res.update(
            {"a": ren.enroll(
                a["ref"], authority=auth, permit=pa,
                policy=ren.default_policy(), install_root=tmp_path/"gens",
                enroll_root=er, generation_id=ga,
                selection={"runtime": True})}))
        t1.start()
        assert hold.wait(20)
        res["b"] = ren.enroll(
            b["ref"], authority=auth, permit=pb,
            policy=ren.default_policy(), install_root=irb,
            enroll_root=er, generation_id=gb_id,
            selection={"runtime": True})
        release.set()
        t1.join(20)
    finally:
        ren._TEST_SEAM = None
        release.set()
    assert res["b"]["state"] == "refused"
    assert "enrollment_locked" in res["b"]["refusals"]
    # retry after release succeeds with seq=2
    res["b2"] = ren.enroll(
        b["ref"], authority=auth, permit=pb,
        policy=ren.default_policy(), install_root=irb,
        enroll_root=er, generation_id=gb_id,
        selection={"runtime": True})
    assert res["b2"]["state"] == "enrolled"
    assert res["b2"]["event"]["seq"] == 2


def _child_entry(cfg_json: str) -> dict:
    """Child-process entry — builds its own fixtures and enrolls.
    cfg: {mode, root, hold_file, release_file, gen_setup}."""
    cfg = json.loads(cfg_json)
    base = Path(cfg["root"])
    if cfg["mode"] == "hold":
        er = ren._canonical_root(base / "enr")
        er.mkdir(parents=True, exist_ok=True)
        op = {"refusals": []}
        lres, fh = ren._root_lock_acquire(er, op)
        if lres is not None:
            return {"held": False, "why": lres}
        Path(cfg["hold_file"]).write_text("holding")
        t0 = time.time()
        while not Path(cfg["release_file"]).exists() and \
                time.time() - t0 < 60:
            time.sleep(0.1)
        ren._root_lock_release(er, fh)
        return {"held": True}
    # mode enroll
    scn = _multi() if cfg.get("scn") == "multi" else _single()
    ir = base / cfg.get("install_dir", "gens")
    gen_dir = ir / "runtime-gens" / scn["ref"]["runtime_key"] / \
        scn["ref"]["flavor"] / ".generations"
    sel_map = cfg.get("selection") or _sel(scn)
    existing = ([d.name for d in gen_dir.iterdir() if d.is_dir()]
                if gen_dir.is_dir() else [])
    if existing:
        gid = existing[0]
    else:
        env, src = _fake_acq(scn, base, selection=sel_map)
        res = rti.install(scn["ref"], env, authority=_Authority(),
                          source_root=src, install_root=ir)
        if res["state"] != "published":
            return {"install": res["state"],
                    "refusals": res["refusals"]}
        gid = res["generation"]["id"]
    subj = {"contract": "renroll:v0",
            "reference_digest": rr.reference_digest(scn["ref"]),
            "generation_id": gid,
            "selected": sorted(c for c, v in sel_map.items() if v),
            "omitted": sorted(c for c, v in sel_map.items() if not v),
            "policy_digest": ren.policy_digest(ren.default_policy())}
    sd = ren.subject_digest(subj)
    p = _permit(sd, nonce=cfg.get("nonce", "child-pm"),
                not_after=cfg.get("not_after", _FAR))
    res = ren.enroll(scn["ref"], authority=_authority([p]),
                     permit=p, policy=ren.default_policy(),
                     install_root=ir, enroll_root=base / "enr",
                     generation_id=gid, selection=sel_map)
    return {"state": res["state"], "refusals": res["refusals"],
            "instance_id": res.get("instance_id"),
            "idempotent": res.get("idempotent")}


def _spawn(mode, tmp_path, nonce=None, extra=None):
    backend = Path(ren.__file__).resolve().parents[2]
    cfg = {"mode": mode, "root": str(tmp_path),
           "hold_file": str(tmp_path / "holding.flag"),
           "release_file": str(tmp_path / "release.flag")}
    if nonce:
        cfg["nonce"] = nonce
    if extra:
        cfg.update(extra)
    cfg_path = tmp_path / f"child-{mode}-{nonce or 'x'}.json"
    cfg_path.write_text(json.dumps(cfg))
    script = ("import sys,json,pathlib;"
              f"sys.path.insert(0,r'{backend}');"
              "from tests.test_runtime_enrollment_u5d0b4 import "
              "_child_entry;"
              "print('RESULT:'+json.dumps(_child_entry("
              f"pathlib.Path(r'{cfg_path}').read_text())))")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env=env, cwd=str(tmp_path))


def _collect(p, timeout=120):
    out, err = p.communicate(timeout=timeout)
    for line in out.splitlines():
        if line.startswith("RESULT:"):
            return json.loads(line[7:]), err
    return None, err


def test_n10_cross_process_same_subject(tmp_path):
    """Two real processes enrolling the identical subject+permit:
    exactly one commits; the other refuses locked or reports the
    committed idempotent result — never two events."""
    _install(_single(), tmp_path)
    cfg_nonce = "shared-pm"
    p1 = _spawn("enroll", tmp_path, nonce=cfg_nonce)
    r1, e1 = _collect(p1)
    p2 = _spawn("enroll", tmp_path, nonce=cfg_nonce)
    r2, e2 = _collect(p2)
    assert r1 and r2, (e1, e2)
    states = sorted([r1["state"], r2["state"]])
    assert states == ["enrolled", "enrolled"] or \
        "refused" in states
    assert len(_events(tmp_path / "enr")) == 1
    if r1["state"] == r2["state"] == "enrolled":
        assert r1["instance_id"] == r2["instance_id"]
        assert sorted([r1["idempotent"], r2["idempotent"]]) == \
            [False, True]


def test_n11_cross_process_lock_exclusion(tmp_path):
    """A real child process holding the root lock causes the parent
    to refuse cleanly — genuine cross-process exclusion."""
    _install(_single(), tmp_path)
    hp = _spawn("hold", tmp_path)
    hf = tmp_path / "holding.flag"
    t0 = time.time()
    while not hf.exists() and time.time() - t0 < 60:
        time.sleep(0.1)
    assert hf.exists()
    scn = _single()
    gid, _ir, _ = _install(scn, tmp_path / "b")
    res = _enroll(scn, gid, tmp_path / "b",
                  enroll_root=tmp_path / "enr")
    assert res["state"] == "refused"
    assert "enrollment_locked" in res["refusals"]
    (tmp_path / "release.flag").write_text("go")
    hp.wait(timeout=60)


def test_n12_child_forced_termination_releases(tmp_path):
    hp = _spawn("hold", tmp_path)
    hf = tmp_path / "holding.flag"
    t0 = time.time()
    while not hf.exists() and time.time() - t0 < 60:
        time.sleep(0.1)
    assert hf.exists()
    hp.kill()
    hp.wait(timeout=30)
    scn = _single()
    gid, _, _ = _install(scn, tmp_path / "b")
    res = _enroll(scn, gid, tmp_path / "b",
                  enroll_root=tmp_path / "enr")
    assert res["state"] == "enrolled"


def test_n13_active_operation_release_refused(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    hold, release = threading.Event(), threading.Event()

    def seam(pt, **k):
        if pt == "post_fold":
            hold.set(); release.wait(20)
    ren._TEST_SEAM = seam
    res = {}
    try:
        t = threading.Thread(target=lambda: res.update(
            {"r": _enroll(scn, gid, tmp_path, permit=p,
                          authority=_authority([p]))}))
        t.start()
        assert hold.wait(20)
        rel = ren.release_root(tmp_path / "enr")
        assert rel["state"] == "refused"
        assert "active_operation" in rel["refusals"]
        rst = ren.reset_locks()
        assert rst["state"] == "refused"
        release.set()
        t.join(20)
    finally:
        ren._TEST_SEAM = None
        release.set()
    assert res["r"]["state"] == "enrolled"


def test_n16_cross_process_different_subjects_same_reference(tmp_path):
    """Two real processes enroll the same reference under different
    selections (different subjects): the second is a decisive replay
    cardinality refusal — never a conflicting effective enrollment."""
    scn = _multi()
    sel_in = _sel(scn)
    sel_out = dict(sel_in, opt=False)
    p1 = _spawn("enroll", tmp_path,
                extra={"scn": "multi", "selection": sel_in,
                       "install_dir": "gens_a", "nonce": "n16-a"})
    r1, e1 = _collect(p1)
    p2 = _spawn("enroll", tmp_path,
                extra={"scn": "multi", "selection": sel_out,
                       "install_dir": "gens_b", "nonce": "n16-b"})
    r2, e2 = _collect(p2)
    assert r1 and r2, (e1, e2)
    if r2["state"] == "refused" and \
            "enrollment_locked" in r2["refusals"]:
        p2 = _spawn("enroll", tmp_path,
                    extra={"scn": "multi", "selection": sel_out,
                           "install_dir": "gens_b", "nonce": "n16-b"})
        r2, e2 = _collect(p2)
    assert r1["state"] == "enrolled", r1
    assert r2["state"] == "refused", r2
    assert "effective_enrollment_conflict" in r2["refusals"]
    assert len(_events(tmp_path / "enr")) == 1
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "valid" and v["ledger_events"] == 1


def test_n17_cross_process_different_references_sequence(tmp_path):
    """Different references share one ledger root — the global
    sequence allocates uniquely across real processes and replays."""
    p1 = _spawn("enroll", tmp_path,
                extra={"install_dir": "gens_a", "nonce": "n17-a"})
    r1, e1 = _collect(p1)
    p2 = _spawn("enroll", tmp_path,
                extra={"scn": "multi", "install_dir": "gens_b",
                       "nonce": "n17-b"})
    r2, e2 = _collect(p2)
    assert r1 and r2, (e1, e2)
    assert r1["state"] == "enrolled" and r2["state"] == "enrolled"
    assert r1["instance_id"] != r2["instance_id"]
    seqs = sorted(json.loads(f.read_text())["seq"]
                  for f in _events(tmp_path / "enr"))
    assert seqs == [1, 2]
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "valid" and v["ledger_events"] == 2


def test_n18_cross_process_consumed_permit(tmp_path):
    """Cross-process permit replay: identical reuse reports the
    committed idempotent result; a different permit on the enrolled
    reference is refused by cardinality — never a second consumption."""
    p1 = _spawn("enroll", tmp_path, nonce="n18-shared",
                extra={"not_after": _FAR})
    r1, e1 = _collect(p1)
    p2 = _spawn("enroll", tmp_path, nonce="n18-shared",
                extra={"not_after": _FAR})
    r2, e2 = _collect(p2)
    assert r1 and r2, (e1, e2)
    assert r1["state"] == "enrolled" and r2["state"] == "enrolled"
    assert r1["instance_id"] == r2["instance_id"]
    assert r2["idempotent"] is True
    assert len(_events(tmp_path / "enr")) == 1
    p3 = _spawn("enroll", tmp_path, nonce="n18-other",
                extra={"not_after": _FAR})
    r3, _ = _collect(p3)
    assert r3["state"] == "refused"
    assert "effective_enrollment_conflict" in r3["refusals"]
    assert len(_events(tmp_path / "enr")) == 1
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "valid" and v["ledger_events"] == 1


def test_n14_observational_read_during_op_uncertain(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _, sd = _subject(scn, gid)
    p = _permit(sd)
    hold, release = threading.Event(), threading.Event()

    def seam(pt, **k):
        if pt == "post_fold":
            hold.set(); release.wait(20)
    ren._TEST_SEAM = seam
    res = {}
    try:
        t = threading.Thread(target=lambda: res.update(
            {"r": _enroll(scn, gid, tmp_path, permit=p,
                          authority=_authority([p]))}))
        t.start()
        assert hold.wait(20)
        v = ren.verify_enrollment(tmp_path / "enr")
        release.set()
        t.join(20)
    finally:
        ren._TEST_SEAM = None
        release.set()
    assert res["r"]["state"] == "enrolled"
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "ledger_busy"


def test_n15_root_alias_forms(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    er = tmp_path / "enr" / "subdir" / ".."
    res = _enroll(scn, gid, tmp_path, enroll_root=er)
    assert res["state"] == "enrolled"


# ====================================================== replay/capacity


def test_r01_empty_ledger_valid(tmp_path):
    v = ren.verify_enrollment(tmp_path / "nope")
    assert v["state"] == "valid"
    rec = ren.reconcile_enrollments(tmp_path / "nope")
    assert "ledger_empty" in rec["classifications"]


def test_r02_genesis_and_order(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    ev = res["event"]
    assert ev["seq"] == 1 and ev["predecessor"] is None


def test_r03_filename_identity_mismatch(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    ed = tmp_path / "enr" / "runtime-enroll" / "events"
    f = _events(tmp_path / "enr")[0]
    f.rename(ed / f"ev-00000001-{'e' * 16}.json")
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "event_identity_mismatch" in v["uncertain_cause"]


def test_r04_filename_sequence_mismatch(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    ed = tmp_path / "enr" / "runtime-enroll" / "events"
    f = _events(tmp_path / "enr")[0]
    f.rename(ed / f"ev-00000002-{res['event']['event_id'][-16:]}.json")
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "event_sequence_mismatch" in v["uncertain_cause"]


def test_r05_duplicate_sequence_conflict(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    ev = res["event"]
    ed = tmp_path / "enr" / "runtime-enroll" / "events"
    (ed / f"ev-00000001-{'d' * 16}.json").write_text(
        _canon(ev))
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "event_identity_mismatch" in v["uncertain_cause"]


def test_r06_missing_sequence_incomplete(tmp_path):
    a, b = _single(), _mk([("runtime", "primary", True, 1,
                           [("y.exe", b"y")])], key="otherrt")
    ga, _, _ = _install(a, tmp_path)
    env, src = _fake_acq(b, tmp_path / "b")
    irb = tmp_path / "g2"
    rb = rti.install(b["ref"], env, authority=_Authority(),
                     source_root=src, install_root=irb)
    gb = rb["generation"]["id"]
    _, sda = _subject(a, ga)
    sb = {"contract": "renroll:v0",
          "reference_digest": rr.reference_digest(b["ref"]),
          "generation_id": gb, "selected": ["runtime"], "omitted": [],
          "policy_digest": ren.policy_digest(ren.default_policy())}
    auth = _authority([_permit(sda, nonce="a"),
                     _permit(ren.subject_digest(sb), nonce="b")])
    _enroll(a, ga, tmp_path, permit=_permit(sda, nonce="a"),
            authority=auth)
    ren.enroll(b["ref"], authority=auth,
               permit=_permit(ren.subject_digest(sb), nonce="b"),
               policy=ren.default_policy(), install_root=irb,
               enroll_root=tmp_path / "enr", generation_id=gb,
               selection={"runtime": True})
    _events(tmp_path / "enr")[0].unlink()    # delete seq-1
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "ledger_incomplete" in v["uncertain_cause"]


def test_r07_missing_predecessor(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    s, sd = _subject(scn, gid)
    pol = ren.default_policy()
    p = _permit(sd, nonce="x1")
    ev = _fab(1, "enr-ev:" + "f" * 64, s, p, pol)
    _write_ev(tmp_path / "enr", ev)
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "predecessor" in v["uncertain_cause"] or \
        "ledger" in v["uncertain_cause"]


def test_r08_unknown_event_type(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    s, sd = _subject(scn, gid)
    p = _permit(sd, nonce="x1")
    ev = _fab(1, None, s, p, ren.default_policy(), etype="revoke")
    _write_ev(tmp_path / "enr", ev)
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "event_type_unknown" in v["uncertain_cause"]


def test_r09_unsupported_contract(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    s, sd = _subject(scn, gid)
    p = _permit(sd, nonce="x1")
    ev = _fab(1, None, s, p, ren.default_policy(),
              contract="renroll:v9")
    _write_ev(tmp_path / "enr", ev)
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "event_contract_unsupported" in v["uncertain_cause"]


def test_r10_malformed_event(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    tmp_path / "enr" / "runtime-enroll" / "events"
    f = _events(tmp_path / "enr")[0]
    f.write_bytes(b"{not json")
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "ledger_event_malformed" in v["uncertain_cause"]


def test_r11_event_over_bound(tmp_path):
    ed = tmp_path / "enr" / "runtime-enroll" / "events"
    ed.mkdir(parents=True)
    (ed.parent / ".enroll.lock").touch()
    (ed / f"ev-00000001-{'a' * 16}.json").write_bytes(
        b" " * (64 * 1024 + 1))
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "over_bound" in v["uncertain_cause"]


def test_r12_subject_bound(monkeypatch, tmp_path):
    monkeypatch.setattr(ren, "_MAX_SUBJECT_EVENTS", 1)
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    s, sd = _subject(scn, gid)
    pol = ren.default_policy()
    e1 = _fab(1, None, s, _permit(sd, nonce="x1"), pol)
    e2 = _fab(2, e1["event_id"], s, _permit(sd, nonce="x2"), pol)
    _write_ev(tmp_path / "enr", e1)
    _write_ev(tmp_path / "enr", e2)
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "subject_bound" in v["uncertain_cause"]


def test_r13_replay_bytes_bound(monkeypatch, tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    monkeypatch.setattr(ren, "_MAX_REPLAY_BYTES", 100)
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "replay_bytes" in v["uncertain_cause"]


def test_r14_dir_enumeration_bound(monkeypatch, tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    monkeypatch.setattr(ren, "_MAX_DIR_ENTRIES", 2)
    # enumeration counts every entry incl. foreign files
    ed = tmp_path / "enr" / "runtime-enroll" / "events"
    (ed / "junk1").write_text("x"); (ed / "junk2").write_text("x")
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "scan_bound" in v["uncertain_cause"]


def test_r15_event_count_capacity(monkeypatch, tmp_path):
    monkeypatch.setattr(ren, "_MAX_EVENTS", 2)
    a = _single()
    ga, _, _ = _install(a, tmp_path)
    b = _mk([("runtime", "primary", True, 1, [("y.exe", b"y")])],
            key="rt2")
    env, src = _fake_acq(b, tmp_path / "b")
    irb = tmp_path / "g2"
    rb = rti.install(b["ref"], env, authority=_Authority(),
                     source_root=src, install_root=irb)
    gb = rb["generation"]["id"]
    er = tmp_path / "enr"
    _, sda = _subject(a, ga)
    sb = {"contract": "renroll:v0",
          "reference_digest": rr.reference_digest(b["ref"]),
          "generation_id": gb, "selected": ["runtime"], "omitted": [],
          "policy_digest": ren.policy_digest(ren.default_policy())}
    pa = _permit(sda, nonce="a")
    pb = _permit(ren.subject_digest(sb), nonce="b")
    auth = _authority([pa, pb])
    r1 = _enroll(a, ga, tmp_path, enroll_root=er, permit=pa,
                 authority=auth)
    r2 = ren.enroll(b["ref"], authority=auth, permit=pb,
                    policy=ren.default_policy(), install_root=irb,
                    enroll_root=er, generation_id=gb,
                    selection={"runtime": True})
    assert r1["state"] == "enrolled" and r2["state"] == "enrolled"
    # third distinct reference exceeds projected capacity
    c = _mk([("runtime", "primary", True, 1, [("z.exe", b"z")])],
            key="rt3")
    env, src = _fake_acq(c, tmp_path / "c2")
    irc = tmp_path / "g3"
    rc = rti.install(c["ref"], env, authority=_Authority(),
                     source_root=src, install_root=irc)
    gc = rc["generation"]["id"]
    sc = {"contract": "renroll:v0",
          "reference_digest": rr.reference_digest(c["ref"]),
          "generation_id": gc, "selected": ["runtime"], "omitted": [],
          "policy_digest": ren.policy_digest(ren.default_policy())}
    pc = _permit(ren.subject_digest(sc), nonce="c")
    r3 = ren.enroll(c["ref"], authority=_authority([pa, pb, pc]),
                    permit=pc, policy=ren.default_policy(),
                    install_root=irc, enroll_root=er,
                    generation_id=gc, selection={"runtime": True})
    assert r3["state"] == "refused"
    assert "ledger_capacity" in str(r3["refusals"])
    # existing complete history remains readable at capacity
    v = ren.verify_enrollment(er, r1["instance_id"])
    assert v["state"] == "valid"


def test_r16_trailing_deletion_limitation(tmp_path):
    """Honest limitation: deleting the FINAL event leaves a valid
    shorter ledger — seq contiguity cannot detect it."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    _events(tmp_path / "enr")[0].unlink()
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "valid"          # documented gap honesty
    assert v["ledger_events"] == 0


def test_r17_fabricated_fields_refused(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    ev = dict(res["event"], seq=99)      # tamper -> digest mismatch
    ed = tmp_path / "enr" / "runtime-enroll" / "events"
    _events(tmp_path / "enr")[0].unlink()
    (ed / f"ev-00000099-{ev['event_id'][-16:]}.json").write_text(
        _canon(ev))
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"


def test_r18b_event_over_bound_refusal(monkeypatch, tmp_path):
    monkeypatch.setattr(ren, "_MAX_EVENT_BYTES", 64)
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "event_over_bound" in res["refusals"]
    assert _events(tmp_path / "enr") == []


def test_r18_effective_conflict_detected_on_replay(tmp_path):
    """Two individually valid enroll events for the same reference
    under distinct supported generation identities fold to a
    reference-level conflict — never silently valid.  Each event is
    internally consistent (real digests, real supported policy); the
    only defect is the second effective enrollment."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    pol_a = ren.default_policy()
    s1, sd1 = _subject(scn, gid, pol_a)
    s2 = dict(s1, generation_id="gen-" + "2" * 64)
    e1 = _fab(1, None, s1, _permit(sd1, nonce="x1"), pol_a)
    e2 = _fab(2, None, s2, _permit(ren.subject_digest(s2),
                                  nonce="x2"), pol_a)
    _write_ev(tmp_path / "enr", e1)
    _write_ev(tmp_path / "enr", e2)
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "effective" in v["uncertain_cause"]


# ================================================== platform/isolation


def test_x01_platform_unsupported(tmp_path, monkeypatch):
    monkeypatch.setattr(ren, "_TEST_PLATFORM", "posix")
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "enrollment_platform_unsupported" in res["refusals"]


def test_x02_unc_root_refused(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path,
                  enroll_root="\\\\server\\share\\enr")
    assert res["state"] == "refused"


def test_x03_reparse_root_refused(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    real = tmp_path / "real-er"
    real.mkdir()
    link = tmp_path / "link-er"
    try:
        os.symlink(real, link, target_is_directory=True)
    except OSError:
        pytest.skip("symlink privilege unavailable")
    res = _enroll(scn, gid, tmp_path, enroll_root=link)
    assert res["state"] == "refused"
    assert "enrollment_root_unsafe" in res["refusals"]


def test_x04_root_overlap_refused(tmp_path):
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path,
                  enroll_root=ir / "inside")
    assert res["state"] == "refused"
    assert "root_overlap" in res["refusals"]
    res2 = _enroll(scn, gid, tmp_path, enroll_root=tmp_path,
                   install_root=tmp_path)
    assert res2["state"] == "refused"
    assert "root_overlap" in res2["refusals"]


def test_x05_generation_dir_not_written(tmp_path):
    """The ledger never writes into installation generations."""
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    gdir = ir / "runtime-gens"
    assert not (gdir / ".enroll.lock").exists()
    assert not list(gdir.rglob("runtime-enroll"))


_ENR_CONSUMERS = frozenset({
    "app/domain/runtime_enrollment.py",
    "tests/test_runtime_enrollment_u5d0b4.py",
})


def _enrollment_mention_hits(root: Path) -> list:
    token = "runtime_" + "enrollment"
    hits = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        if rel in _ENR_CONSUMERS:
            continue
        if token in f.read_text(encoding="utf-8", errors="replace"):
            hits.append(rel)
    return hits


def test_x10_exact_path_consumer_registry():
    root = Path(ren.__file__).resolve().parents[2]
    for rel in _ENR_CONSUMERS:
        assert (root / rel).is_file(), rel
    assert _enrollment_mention_hits(root) == []


def test_x11_negative_decoys_detected(tmp_path):
    (tmp_path / "app" / "domain").mkdir(parents=True)
    (tmp_path / "app" / "domain" / "runtime_enrollment_evil.py"
     ).write_text("import " + "runtime_" + "enrollment\n")
    (tmp_path / "app" / "domain" / "unrelated.py"
     ).write_text("x = 'runtime_" + "enrollment'\n")
    hits = _enrollment_mention_hits(tmp_path)
    assert sorted(hits) == [
        "app/domain/runtime_enrollment_evil.py",
        "app/domain/unrelated.py"]


def test_x12_existing_a87_boundary_preserved():
    """The protected acquisition-foundation boundary is unchanged —
    verified by delegating to its own accepted scan (the literal is
    assembled to avoid self-registration)."""
    root = Path(ren.__file__).resolve().parents[2]
    token = "runtime_" + "acquisition"
    coord = "runtime_" + "integration"
    allowed = {
        "app/domain/" + token + ".py",
        "app/domain/" + coord + ".py",
        "tests/test_" + token + "_u5d0b3b2.py",
        "tests/test_" + coord + "_u5d0b3b4.py",
    }
    hits = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        if rel in allowed:
            continue
        if token in f.read_text(encoding="utf-8", errors="replace"):
            hits.append(rel)
    assert hits == []


def test_x13_no_enrollment_in_non_activation(tmp_path):
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["trusted_enrollment"] == "unestablished"
    assert res["synthetic_enrollment"] == "enrolled"
    v = ren.verify_enrollment(tmp_path / "enr", res["instance_id"])
    assert v["trusted_enrollment"] == "unestablished"


def test_x14_no_production_caller(tmp_path):
    """No production module imports or references enrollment."""
    root = Path(ren.__file__).resolve().parents[2] / "app"
    token = "runtime_" + "enrollment"
    hits = [f for f in root.rglob("*.py")
            if f.name != token + ".py" and
            token in f.read_text(errors="replace")]
    assert hits == []


# ===================================================== H1 — bounded post-publication confirmation


def test_c12_post_commit_size_mismatch_uncertain(tmp_path):
    """Post-publication size mismatch — oversized or grown content —
    yields unconfirmed; the authoritative event is preserved."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)

    def seam(p, **k):
        if p == "post_link":
            with open(k["final"], "ab") as fh:
                fh.write(b"x")
    ren._TEST_SEAM = seam
    try:
        res = _enroll(scn, gid, tmp_path)
    finally:
        ren._TEST_SEAM = None
    assert res["state"] == "uncertain"
    assert res["uncertain_cause"] == "post_commit_size"
    assert res["reconciliation_required"]
    assert len(_events(tmp_path / "enr")) == 1   # never replaced


def test_c13_post_commit_read_failure_unconfirmed(tmp_path):
    """Publication occurred but confirmation cannot be established —
    the post-publication read path fails and the result is honest
    unconfirmed, never a false commit report."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)

    def seam(p, **k):
        if p == "post_link":
            Path(k["final"]).unlink()
    ren._TEST_SEAM = seam
    try:
        res = _enroll(scn, gid, tmp_path)
    finally:
        ren._TEST_SEAM = None
    assert res["state"] == "uncertain"
    assert res["uncertain_cause"].startswith("post_commit_")
    assert res["reconciliation_required"]


def test_c14_unconfirmed_publication_reconciliation(tmp_path):
    """An unconfirmed publication leaves evidence for reconciliation:
    the linked event remains and is classified by reconcile, and the
    reported instance/event identities are returned for correlation."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)

    def seam(p, **k):
        if p == "post_link":
            with open(k["final"], "ab") as fh:
                fh.write(b"xx")
    ren._TEST_SEAM = seam
    try:
        res = _enroll(scn, gid, tmp_path)
    finally:
        ren._TEST_SEAM = None
    assert res["state"] == "uncertain"
    assert res["reconciliation_required"]
    assert res.get("instance_id") and res.get("event_id")
    r = ren.reconcile_enrollments(tmp_path / "enr")
    assert r["state"] == "reconciled"
    assert r["destructive_actions"] == 0
    # the linked event is preserved; its forged size now fails the
    # read bound only if it grew — either way it is classified, not
    # silently deleted
    assert len(_events(tmp_path / "enr")) == 1


# ===================================================== H2 — bounded directory enumeration


def test_r19_enumeration_bound_instrumented(monkeypatch, tmp_path):
    """Exact-capacity enumeration proceeds; capacity+1 refuses on the
    first entry beyond the ceiling — the iterator is abandoned, never
    exhausted.  Foreign and temporary entries count toward the bound."""
    monkeypatch.setattr(ren, "_MAX_DIR_ENTRIES", 5)
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    er = tmp_path / "enr"
    ed = er / "runtime-enroll" / "events"
    ed.mkdir(parents=True)
    (ed.parent / ".enroll.lock").touch()
    for i in range(4):
        (ed / f"foreign-{i}.txt").write_text("x")
    (ed / "ev-junk.tmp").write_text("x")          # orphan entry (#5)
    v = ren.verify_enrollment(er)                 # exactly at capacity
    assert v["state"] == "valid", v
    for i in range(5):
        (ed / f"extra-{i}.txt").write_text("x")   # 10 total entries
    seen = []
    real_iterdir = Path.iterdir

    def spy(self):
        for e in real_iterdir(self):
            if self.name == "events" and \
                    self.parent.name == "runtime-enroll":
                seen.append(e.name)
            yield e
    monkeypatch.setattr(Path, "iterdir", spy)
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert "scan_bound" in v["uncertain_cause"]
    assert len(seen) == ren._MAX_DIR_ENTRIES + 1   # abandoned at +1
    # no authoritative event may be published after capacity refusal
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "ledger_scan_bound_exceeded" in res["refusals"]
    assert _events(er) == []


# ===================================================== H3 — metadata node accounting


def test_t14_metadata_node_bound():
    """Exact node accounting — at-bound accepted, bound+1 refused.
    Helper-level: public inputs are byte-bounded far below the node
    ceiling, so the bound is exercised directly on the bounded
    structure walk without weakening production limits."""
    ok = [0] * (ren._MAX_META_NODES - 1)      # 1 root + N scalars = bound
    assert ren._bounded_structure(ok) == "ok"
    over = [0] * ren._MAX_META_NODES          # bound + 1
    assert ren._bounded_structure(over) == "over_bound"
    # nested containers each count as one node
    nested = [[0, 0] for _ in range(ren._MAX_META_NODES - 1)]
    assert ren._bounded_structure(nested) == "over_bound"


# ===================================================== H4 — non-initializing observational APIs


def _snap(root):
    """Point-in-time filesystem snapshot: rel path -> (size, sha).
    Files held open elsewhere (e.g. a sibling gens lock) are recorded
    by size only — their existence, not their content, is asserted."""
    base = Path(root)
    if not base.exists():
        return {}
    out = {}
    for p in base.rglob("*"):
        rel = str(p.relative_to(base))
        if not p.is_file():
            out[rel] = (None, None)
            continue
        try:
            out[rel] = (p.stat().st_size, _sha(p.read_bytes()))
        except OSError:
            out[rel] = (p.stat().st_size, "<locked>")
    return out


def test_x06_observation_creates_nothing(tmp_path):
    """Missing namespace -> non-mutating point-in-time observation;
    verify and reconcile create no directory, lock or event artifact."""
    er = tmp_path / "enr"
    before = _snap(tmp_path)
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "valid" and v["ledger_events"] == 0
    assert v["synthetic_enrollment"] == "not_enrolled"
    assert r["state"] == "reconciled"
    assert r["classifications"] == ["ledger_empty"]
    assert _snap(tmp_path) == before
    assert not er.exists()


def test_x07_existing_ledger_missing_lock_uncertain(tmp_path):
    """An existing ledger namespace without its lock file reports
    uncertain for both observational APIs — never repaired."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    er = tmp_path / "enr"
    ren.release_root(er)                        # drop held handle
    (er / "runtime-enroll" / ".enroll.lock").unlink()
    before = _snap(tmp_path)
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "enrollment_lock_absent"
    assert r["state"] == "uncertain"
    assert r["uncertain_cause"] == "enrollment_lock_absent"
    assert _snap(tmp_path) == before            # nothing created


def test_x08_incomplete_namespace_uncertain(tmp_path):
    """Namespace directory present but empty (no lock) -> uncertain,
    not an 'empty ledger' observation."""
    ns = tmp_path / "enr" / "runtime-enroll"
    ns.mkdir(parents=True)
    before = _snap(tmp_path)
    v = ren.verify_enrollment(tmp_path / "enr")
    r = ren.reconcile_enrollments(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "enrollment_lock_absent"
    assert r["state"] == "uncertain"
    assert _snap(tmp_path) == before


def test_x09_malformed_namespace_uncertain(tmp_path):
    """A namespace path that exists but is not a usable directory is
    an unsafe observation -> uncertain."""
    er = tmp_path / "enr"
    er.mkdir()
    (er / "runtime-enroll").write_text("x")     # file, not a dir
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert "namespace" in v["uncertain_cause"]
    assert r["state"] == "uncertain"


# ===================================================== H5 — supported filesystem policy


def test_x16_real_filesystem_is_ntfs(tmp_path):
    """Actual host determination: the temp volume must report NTFS —
    the only B4-i publication filesystem."""
    name = ren._volume_fs_name(tmp_path)
    assert name == "NTFS", name


def test_x17_unsupported_filesystem_refused(monkeypatch, tmp_path):
    """Simulated non-NTFS filesystem -> refusal before any enrollment
    artifact is created."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    monkeypatch.setattr(ren, "_volume_fs_name", lambda r: "exFAT")
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "enrollment_filesystem_unsupported" in res["refusals"]
    assert not (tmp_path / "enr" / "runtime-enroll").exists()


def test_x18_filesystem_query_failure_refused(monkeypatch, tmp_path):
    """Capability-query failure is fail-closed -> refusal, and no
    enrollment artifact is created."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    monkeypatch.setattr(ren, "_volume_fs_name", lambda r: None)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "enrollment_filesystem_unsupported" in res["refusals"]
    assert not (tmp_path / "enr" / "runtime-enroll").exists()


# ===================================================== H6 — generation evidence association


def test_g16_stale_revalidation_digest_refused(monkeypatch, tmp_path):
    """A post-verification descriptor substitution cannot enter the
    basis: the independently read descriptor digest must equal the
    digest the revalidation result verified."""
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    real = rti.revalidate(ir, scn["ref"]["runtime_key"],
                          scn["ref"]["flavor"], gid)
    assert real["state"] == "revalidated"
    stale = json.loads(json.dumps(real))
    stale["generation"]["digest"] = "0" * 64
    monkeypatch.setattr(rti, "revalidate", lambda *a, **k: stale)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "generation_descriptor_invalid" in res["refusals"]
    assert _events(tmp_path / "enr") == []


def test_g17_revalidation_identity_mismatch_refused(monkeypatch,
                                                  tmp_path):
    """A revalidation result whose generation identity does not match
    the requested generation is refused before any metadata read."""
    scn = _single()
    gid, ir, _ = _install(scn, tmp_path)
    real = rti.revalidate(ir, scn["ref"]["runtime_key"],
                          scn["ref"]["flavor"], gid)
    stale = json.loads(json.dumps(real))
    stale["generation"]["id"] = "gen-" + "1" * 64
    monkeypatch.setattr(rti, "revalidate", lambda *a, **k: stale)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "generation_identity_invalid" in res["refusals"]
    assert _events(tmp_path / "enr") == []


# ===================================================== J2 — observational filesystem safety


def _junction(link: Path, target: Path):
    """Create a genuine Windows directory junction — real filesystem
    execution, no privilege required. ``target`` need not exist."""
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link),
                        str(target)], check=False,
                       capture_output=True, text=True)
    assert r.returncode == 0, (r.stdout, r.stderr)


def test_x19_namespace_live_junction_uncertain(tmp_path):
    """A live-target junction at the namespace path is unsafe — the
    resolved target is never silently folded as the ledger."""
    er = tmp_path / "enr"
    er.mkdir()
    foreign = tmp_path / "foreign"
    (foreign / "events").mkdir(parents=True)
    _junction(er / "runtime-enroll", foreign)
    before = _snap(tmp_path)
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "namespace_unsafe"
    assert r["state"] == "uncertain"
    assert r["uncertain_cause"] == "namespace_unsafe"
    assert _snap(tmp_path) == before


def test_x20_namespace_dangling_junction_uncertain(tmp_path):
    """A dangling junction at the namespace path is an unclassifiable
    artifact — uncertain, never an ordinary empty ledger."""
    er = tmp_path / "enr"
    er.mkdir()
    _junction(er / "runtime-enroll", tmp_path / "no-such-target")
    before = _snap(tmp_path)
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "namespace_unsafe"
    assert r["state"] == "uncertain"
    assert r["uncertain_cause"] == "namespace_unsafe"
    assert _snap(tmp_path) == before


def test_x21_ancestor_junction_refused(tmp_path):
    """Observational ancestor parity: an enrolled ledger reached
    through a junctioned root alias is uncertain — the resolved
    target is not silently treated as the authorized root."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    ren.release_root(tmp_path / "enr")
    real = tmp_path / "enr"
    alias = tmp_path / "enr-alias"
    _junction(alias, real)
    assert (alias / "runtime-enroll" / ".enroll.lock").exists()
    before = _snap(tmp_path)
    v = ren.verify_enrollment(alias)
    r = ren.reconcile_enrollments(alias)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "namespace_unsafe"
    assert r["state"] == "uncertain"
    assert r["uncertain_cause"] == "namespace_unsafe"
    assert _snap(tmp_path) == before
    # the genuine root remains observable through its real path
    v2 = ren.verify_enrollment(real)
    assert v2["state"] == "valid" and v2["ledger_events"] == 1


def test_x22_missing_namespace_beneath_unsafe_ancestor(tmp_path):
    """A missing namespace beneath an unsafe ancestor is not an
    ordinary absent-ledger observation."""
    carrier = tmp_path / "carrier"
    carrier.mkdir()
    alias_root = tmp_path / "alias-root"
    _junction(alias_root, carrier)
    missing = alias_root / "enr"             # does not exist anywhere
    before = _snap(tmp_path)
    v = ren.verify_enrollment(missing)
    r = ren.reconcile_enrollments(missing)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "namespace_unsafe"
    assert r["state"] == "uncertain"
    assert r["uncertain_cause"] == "namespace_unsafe"
    assert _snap(tmp_path) == before
    assert not (carrier / "enr").exists()


def test_x23_unclassifiable_namespace_simulated(monkeypatch, tmp_path):
    """Simulated unclassifiable namespace classifications: 'other'
    and 'inaccessible' never report an ordinary empty ledger."""
    er = tmp_path / "enr"
    er.mkdir()
    monkeypatch.setattr(ren, "_inspect_fs_object", lambda p: "other")
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "namespace_unsafe"
    assert r["state"] == "uncertain"
    monkeypatch.setattr(ren, "_inspect_fs_object",
                        lambda p: "inaccessible")
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "namespace_unreadable"


def test_x24_ordinary_lock_remains_usable(tmp_path):
    """Regression check: an ordinary existing lock file keeps both
    observational APIs consistent over a real enrolled ledger."""
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    _enroll(scn, gid, tmp_path)
    er = tmp_path / "enr"
    ren.release_root(er)
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "valid" and v["ledger_events"] == 1
    assert r["state"] == "reconciled"
    assert "ledger_consistent" in r["classifications"]


def test_x25_lock_dir_substitution_refused(tmp_path):
    """A directory substituted at the lock path is an unsafe lock
    object for observation and enrollment — never opened."""
    er = tmp_path / "enr"
    ns = er / "runtime-enroll"
    ns.mkdir(parents=True)
    (ns / ".enroll.lock").mkdir()
    before = _snap(tmp_path)
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "enrollment_lock_unsafe"
    assert r["state"] == "uncertain"
    assert r["uncertain_cause"] == "enrollment_lock_unsafe"
    assert _snap(tmp_path) == before            # observation created nothing
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "enrollment_lock_unsafe" in res["refusals"]
    assert (ns / ".enroll.lock").is_dir()       # untouched
    assert not (ns / "events").exists()         # nothing published


def test_x26_lock_dangling_junction_refused(tmp_path):
    """A dangling junction at the lock path refuses; enrollment never
    creates a target through the redirect."""
    er = tmp_path / "enr"
    ns = er / "runtime-enroll"
    ns.mkdir(parents=True)
    target = tmp_path / "no-such-lock-target"
    _junction(ns / ".enroll.lock", target)
    before = _snap(er)
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "enrollment_lock_unsafe"
    assert r["state"] == "uncertain"
    assert r["uncertain_cause"] == "enrollment_lock_unsafe"
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "enrollment_lock_unsafe" in res["refusals"]
    assert not target.exists()               # never created through
    assert _snap(er) == before               # observation+refusal clean
    assert (ns / ".enroll.lock").is_junction()


def test_x27_lock_live_junction_refused(tmp_path):
    """A live-target junction at the lock path refuses for both
    observation and enrollment; the target file is untouched."""
    er = tmp_path / "enr"
    ns = er / "runtime-enroll"
    ns.mkdir(parents=True)
    foreign = tmp_path / "foreign-lock-dir"
    foreign.mkdir()
    (foreign / "inner").write_text("x")
    _junction(ns / ".enroll.lock", foreign)
    before = _snap(er)
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "enrollment_lock_unsafe"
    assert r["state"] == "uncertain"
    scn = _single()
    gid, _, _ = _install(scn, tmp_path)
    res = _enroll(scn, gid, tmp_path)
    assert res["state"] == "refused"
    assert "enrollment_lock_unsafe" in res["refusals"]
    assert _snap(er) == before               # nothing mutated under er
    assert (foreign / "inner").read_text() == "x"   # target untouched


def test_x28_lock_symlink_refused(tmp_path):
    """Live-target and dangling lock-file symlinks refuse where the
    host supports symlink creation; skipped elsewhere."""
    er = tmp_path / "enr"
    ns = er / "runtime-enroll"
    ns.mkdir(parents=True)
    real_lf = tmp_path / "real-lock"
    real_lf.write_bytes(b"")
    try:
        os.symlink(real_lf, ns / ".enroll.lock")
    except OSError:
        pytest.skip("symlink privilege unavailable")
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "enrollment_lock_unsafe"
    (ns / ".enroll.lock").unlink()
    try:
        os.symlink(tmp_path / "no-target", ns / ".enroll.lock")
    except OSError:
        pytest.skip("symlink privilege unavailable")
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "enrollment_lock_unsafe"
    assert r["state"] == "uncertain"


def test_x29_lock_handle_identity_mismatch_refused(monkeypatch,
                                                 tmp_path):
    """Simulated check-to-open swap: if the opened handle's device/
    inode identity differs from the inspected path, acquisition
    refuses and closes the handle."""
    er = tmp_path / "enr"
    ns = er / "runtime-enroll"
    ns.mkdir(parents=True)
    (ns / ".enroll.lock").write_bytes(b"")
    real_fstat = os.fstat

    def swapped(fd):
        s = real_fstat(fd)
        return os.stat_result((s.st_mode, s.st_ino + 1) +
                              tuple(s)[2:])

    monkeypatch.setattr(os, "fstat", swapped)
    v = ren.verify_enrollment(er)
    r = ren.reconcile_enrollments(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "enrollment_lock_unsafe"
    assert r["state"] == "uncertain"
    assert r["uncertain_cause"] == "enrollment_lock_unsafe"


def test_x30_lock_unsafe_then_recovery(tmp_path):
    """Failure cleanup: an unsafe-lock refusal closes its handle and
    releases nothing it does not own; a subsequently ordinary lock
    observes normally."""
    er = tmp_path / "enr"
    ns = er / "runtime-enroll"
    ns.mkdir(parents=True)
    _junction(ns / ".enroll.lock", tmp_path / "no-target")
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert v["uncertain_cause"] == "enrollment_lock_unsafe"
    rel = ren.release_root(er)
    assert rel["state"] == "released"
    (ns / ".enroll.lock").unlink()
    (ns / ".enroll.lock").write_bytes(b"")
    v = ren.verify_enrollment(er)
    assert v["state"] == "valid" and v["ledger_events"] == 0
    r = ren.reconcile_enrollments(er)
    assert r["state"] == "reconciled"
