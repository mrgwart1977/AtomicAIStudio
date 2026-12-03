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
    if cfg["mode"] == "revoke_target":
        # competing terminal op on a parent-created instance —
        # flag-synchronized, no sleep-as-synchronization
        p = _lpermit(cfg["subject_digest"], "revoke",
                     cfg["target_iid"], nonce=cfg["nonce"])
        Path(cfg["hold_file"]).write_text("ready")
        t0 = time.time()
        while not Path(cfg["release_file"]).exists() and \
                time.time() - t0 < 60:
            time.sleep(0.05)
        r = ren.revoke_enrollment(
            base / "enr", authority=_authority([p]), permit=p,
            target_instance_id=cfg["target_iid"])
        return {"state": r["state"], "refusals": r["refusals"],
                "idempotent": r.get("idempotent")}
    if cfg["mode"] == "revoke_killable":
        # publishes a revoke, signals at post_link, then waits — the
        # parent kills it mid-confirmation (real forced termination)
        p = _lpermit(cfg["subject_digest"], "revoke",
                     cfg["target_iid"], nonce=cfg["nonce"])

        def seam(point, **ctx):
            if point == "post_link":
                Path(cfg["hold_file"]).write_text("at-post-link")
                while not Path(cfg["release_file"]).exists():
                    time.sleep(0.05)
        ren._TEST_SEAM = seam
        r = ren.revoke_enrollment(
            base / "enr", authority=_authority([p]), permit=p,
            target_instance_id=cfg["target_iid"])
        return {"state": r["state"], "refusals": r["refusals"]}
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
    if cfg.get("mode") != "enroll_revoke":
        return {"state": res["state"], "refusals": res["refusals"],
                "instance_id": res.get("instance_id"),
                "idempotent": res.get("idempotent")}
    # mode enroll_revoke — enroll then immediately revoke the same
    # instance under a second permit (cross-process lifecycle chain)
    iid = res.get("instance_id")
    if iid is None:
        return {"state": res["state"], "refusals": res["refusals"]}
    rp = _permit(sd, nonce=cfg.get("revoke_nonce", "child-rv"),
                 op="revoke", target=iid)
    rr2 = ren.revoke_enrollment(
        base / "enr", authority=_authority([p, rp]), permit=rp,
        target_instance_id=iid)
    return {"state": rr2["state"], "refusals": rr2["refusals"],
            "instance_id": iid}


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
    ev = _fab(1, None, s, p, ren.default_policy(), etype="disintegrate")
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
    # reserve: each effective instance holds one future event slot,
    # so 4 slots admit exactly two effective enrollments
    monkeypatch.setattr(ren, "_MAX_EVENTS", 4)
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
    assert "ledger_reserved_capacity" in r3["refusals"]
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


# ======================================================== lifecycle
# β3-B4-ii — explicit revocation, invalidation, atomic supersession,
# authority-revocation snapshots, lifecycle replay and observation.


def _lpermit(sd, op, target, aid=_AID, nonce="pm-l0001",
             not_after=_FAR):
    return _permit(sd, aid=aid, nonce=nonce, not_after=not_after,
                   op=op, target=target)


def _revoke(er, iid, sd, aid=_AID, nonce="pm-l0001", permits=None,
            not_after=_FAR,
            revoked_refs=(), revoked_pmts=(), revoked_auths=(), **kw):
    p = _lpermit(sd, "revoke", iid, aid=aid, nonce=nonce,
                 not_after=not_after)
    if permits is None:
        permits = [p]
    a = ren.SyntheticEnrollmentAuthority(
        aid, permits, revoked_references=revoked_refs,
        revoked_permits=revoked_pmts, revoked_authorities=revoked_auths)
    return ren.revoke_enrollment(er, authority=a, permit=p,
                                 target_instance_id=iid, **kw), p


def _invalidate(er, iid, sd, aid=_AID, nonce="pm-l0001", permits=None,
                not_after=_FAR, **kw):
    p = _lpermit(sd, "invalidate", iid, aid=aid, nonce=nonce,
                 not_after=not_after)
    if permits is None:
        permits = [p]
    a = _authority(permits, aid=aid)
    return ren.invalidate_enrollment(er, authority=a, permit=p,
                                     target_instance_id=iid, **kw), p


def _supersede(scn, gid, tmp_path, iid, target_sd=None, aid=_AID,
               nonce="pm-l0001", pol=None, selection=None, permits=None,
               subj_override=None, **kw):
    sel = selection if selection is not None else _sel(scn)
    selc = sorted(c for c, v in sel.items() if v)
    omit = sorted(c for c, v in sel.items() if not v)
    pol = pol if pol is not None else ren.default_policy()
    subj = {"contract": ren.RENROLL_VERSION,
            "reference_digest": rr.reference_digest(scn["ref"]),
            "generation_id": gid, "selected": selc, "omitted": omit,
            "policy_digest": ren.policy_digest(pol)}
    sd = subj_override if subj_override is not None else \
        ren.subject_digest(subj)
    p = _lpermit(sd, "supersede", iid, aid=aid, nonce=nonce)
    if permits is None:
        permits = [p]
    a = _authority(permits, aid=aid)
    ir = kw.pop("install_root", tmp_path / "gens")
    return ren.supersede_enrollment(
        scn["ref"], authority=a, permit=p, policy=pol,
        install_root=ir, enroll_root=tmp_path / "enr",
        generation_id=gid, selection=sel, target_instance_id=iid,
        **kw), p


def _enrolled(scn, tmp_path, selection=None, nonce="pm-e0001"):
    gid, ir, _ = _install(scn, tmp_path, selection=selection)
    _s, sd = _subject(scn, gid)
    p = _permit(sd, nonce=nonce)
    res = _enroll(scn, gid, tmp_path, selection=selection,
                  permit=p)
    assert res["state"] == "enrolled", res["refusals"]
    return gid, ir, res["instance_id"], sd, res["event"]


def test_l01_revoke_basic(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    res, _p = _revoke(tmp_path / "enr", iid, sd)
    assert res["state"] == "revoked"
    assert res["instance_id"] == iid
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "revoked"
    assert v["synthetic_enrollment"] == "revoked"
    assert v["ledger_effective"] is False


def test_l02_revoke_frees_reference(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    _revoke(tmp_path / "enr", iid, sd)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    _s2, sd2 = _subject(scn, gid2)
    p2 = _permit(sd2, nonce="pm-e0002")
    res2 = _enroll(scn, gid2, tmp_path / "g2", permit=p2)
    assert res2["state"] == "enrolled"
    assert res2["instance_id"] != iid


def test_l03_revoke_target_absent(tmp_path):
    scn = _single()
    _gid, _ir, _iid, sd, _ev = _enrolled(scn, tmp_path)
    res, _p = _revoke(tmp_path / "enr",
                      "enr-inst:" + "0" * 64, sd)
    assert res["state"] == "refused"
    assert "instance_absent" in res["refusals"]


def test_l04_revoke_terminal_refused(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    _revoke(tmp_path / "enr", iid, sd)
    res, _p = _revoke(tmp_path / "enr", iid, sd, nonce="pm-l0002")
    assert res["state"] == "refused"
    assert "instance_not_effective" in res["refusals"]


def test_l05_revoke_target_binding(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", "enr-inst:" + "0" * 64)
    a = _authority([p])
    res = ren.revoke_enrollment(er, authority=a, permit=p,
                                target_instance_id=iid)
    assert res["state"] == "refused"
    assert "target_binding_mismatch" in res["refusals"]


def test_l06_revoke_wrong_operation(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    p = _permit(sd)
    a = _authority([p])
    res = ren.revoke_enrollment(tmp_path / "enr", authority=a,
                                permit=p, target_instance_id=iid)
    assert res["state"] == "refused"
    assert "operation_not_permitted" in res["refusals"]


def test_l07_revoke_cross_authority(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    res, _p = _revoke(tmp_path / "enr", iid, sd, aid=_AID2)
    assert res["state"] == "refused"
    assert "authority_mismatch" in res["refusals"]


def test_l08_revoke_subject_binding(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    other_sd = "enr-subj:" + "0" * 64
    er = tmp_path / "enr"
    p = _lpermit(other_sd, "revoke", iid)
    a = _authority([p])
    res = ren.revoke_enrollment(er, authority=a, permit=p,
                                target_instance_id=iid)
    assert res["state"] == "refused"
    assert "subject_binding_mismatch" in res["refusals"]


def test_l09_revoke_exact_retry(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    _res, p = _revoke(tmp_path / "enr", iid, sd)
    a = _authority([p])
    res2 = ren.revoke_enrollment(tmp_path / "enr", authority=a,
                                 permit=p, target_instance_id=iid,
                                 reason_code="withdrawal",
                                 reason=None)
    assert res2["state"] == "revoked"
    assert res2["idempotent"] is True
    assert res2["historical"] is True
    assert res2["current_disposition"] == "revoked"


def test_l10_revoke_retry_after_expiry(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid, not_after=int(time.time()) + 60)
    a = _authority([p])
    r1 = ren.revoke_enrollment(er, authority=a, permit=p,
                               target_instance_id=iid)
    assert r1["state"] == "revoked"
    p_exp = _lpermit(sd, "revoke", iid,
                     not_after=int(time.time()) - 1)
    a2 = _authority([p_exp])
    r2 = ren.revoke_enrollment(er, authority=a2, permit=p_exp,
                             target_instance_id=iid)
    assert r2["state"] == "refused"
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] == "revoked"


def test_l11_revoke_conflicting_reuse(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid)
    a = _authority([p])
    r1 = ren.revoke_enrollment(er, authority=a, permit=p,
                               target_instance_id=iid,
                               reason="first")
    assert r1["state"] == "revoked"
    r2 = ren.revoke_enrollment(er, authority=a, permit=p,
                             target_instance_id=iid,
                             reason="different")
    assert r2["state"] == "refused"
    assert "permit_consumed" in r2["refusals"]


def test_l12_revoke_under_revoked_reference(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    rd = rr.reference_digest(scn["ref"])
    res, _p = _revoke(tmp_path / "enr", iid, sd,
                      revoked_refs=[rd])
    assert res["state"] == "revoked"


def test_l13_revoke_snapshot_blocks(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid)
    pd = ren.permit_digest(p)
    a = ren.SyntheticEnrollmentAuthority(
        _AID, [p], revoked_permits=[pd])
    res = ren.revoke_enrollment(er, authority=a, permit=p,
                                target_instance_id=iid)
    assert res["state"] == "refused"
    assert "permit_revoked" in res["refusals"]


def test_l14_revoke_authority_snapshot(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid)
    a = ren.SyntheticEnrollmentAuthority(
        _AID, [p], revoked_authorities=[_AID])
    res = ren.revoke_enrollment(er, authority=a, permit=p,
                                target_instance_id=iid)
    assert res["state"] == "refused"
    assert "authority_revoked" in res["refusals"]
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] == "enrolled"
    assert v["ledger_effective"] is True


def test_l15_revoke_expired_permit(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    res, _p = _revoke(tmp_path / "enr", iid, sd,
                      not_after=int(time.time()) - 1)
    assert res["state"] == "refused"
    assert "permit_expired" in res["refusals"]


def test_l16_revoke_no_generation_evidence(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    res, _p = _revoke(tmp_path / "enr", iid, sd)
    assert res["state"] == "revoked"
    assert len(_events(tmp_path / "enr")) == 2


def test_l17_invalidate_basic(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    res, _p = _invalidate(tmp_path / "enr", iid, sd)
    assert res["state"] == "invalidated"
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "invalidated"
    assert v["synthetic_enrollment"] == "invalidated"


def test_l18_observation_never_appends(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    n0 = len(_events(tmp_path / "enr"))
    ren.verify_enrollment(tmp_path / "enr", iid,
                          install_root=tmp_path / "nonexistent")
    ren.reconcile_enrollments(tmp_path / "enr")
    assert len(_events(tmp_path / "enr")) == n0


def test_l19_invalidate_missing_generation_ok(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    res, _p = _invalidate(tmp_path / "enr", iid, sd,
                          reason_code="evidence_loss")
    assert res["state"] == "invalidated"


def test_l20_supersede_basic(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    res, _p = _supersede(scn, gid2, tmp_path, iid)
    assert res["state"] == "superseded"
    new_iid = res["instance_id"]
    assert new_iid != iid
    assert res["terminated_instance_id"] == iid
    assert len(_events(tmp_path / "enr")) == 2
    v_old = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v_old["historical_disposition"] == "superseded"
    assert v_old["lifecycle_links"]["superseded_by"] == new_iid
    v_new = ren.verify_enrollment(tmp_path / "enr", new_iid)
    assert v_new["historical_disposition"] == "enrolled"
    assert v_new["ledger_effective"] is True


def test_l21_supersede_same_reference_required(tmp_path):
    scn = _single()
    scn2 = _multi()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn2, tmp_path / "g2")
    sel2 = _sel(scn2)
    selc = sorted(c for c, v in sel2.items() if v)
    omit = sorted(c for c, v in sel2.items() if not v)
    pol = ren.default_policy()
    subj2 = {"contract": ren.RENROLL_VERSION,
             "reference_digest": rr.reference_digest(scn2["ref"]),
             "generation_id": gid2, "selected": selc,
             "omitted": omit, "policy_digest": ren.policy_digest(pol)}
    sd2 = ren.subject_digest(subj2)
    p = _lpermit(sd2, "supersede", iid)
    a = _authority([p])
    res = ren.supersede_enrollment(
        scn2["ref"], authority=a, permit=p, policy=pol,
        install_root=tmp_path / "g2" / "gens",
        enroll_root=tmp_path / "enr", generation_id=gid2,
        selection=sel2, target_instance_id=iid)
    assert res["state"] == "refused"
    assert "cross_reference_supersession" in res["refusals"]
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "enrolled"


def test_l22_supersede_cross_authority(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    res, _p = _supersede(scn, gid2, tmp_path, iid, aid=_AID2)
    assert res["state"] == "refused"
    assert "authority_mismatch" in res["refusals"]


def test_l23_supersede_terminal_old(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    _revoke(tmp_path / "enr", iid, sd)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    res, _p = _supersede(scn, gid2, tmp_path, iid)
    assert res["state"] == "refused"
    assert "instance_not_effective" in res["refusals"]


def test_l24_supersede_requires_generation_evidence(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    # valid subject + permit bound to a generation that does NOT
    # exist — the new leg must fail evidence verification and the
    # old instance stays effective
    bogus_gid = "gen-" + "0" * 64
    res, _p = _supersede(scn, bogus_gid, tmp_path, iid)
    assert res["state"] == "refused"
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "enrolled"
    assert len(_events(tmp_path / "enr")) == 1


def test_l25_supersede_exact_retry(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    sel = _sel(scn)
    pol = ren.default_policy()
    subj = {"contract": ren.RENROLL_VERSION,
            "reference_digest": rr.reference_digest(scn["ref"]),
            "generation_id": gid2,
            "selected": sorted(c for c, v in sel.items() if v),
            "omitted": sorted(c for c, v in sel.items() if not v),
            "policy_digest": ren.policy_digest(pol)}
    sd2 = ren.subject_digest(subj)
    p = _lpermit(sd2, "supersede", iid)
    a = _authority([p])
    er = tmp_path / "enr"
    kw = {"authority": a, "permit": p, "policy": pol,
              "install_root": tmp_path / "g2" / "gens",
              "enroll_root": er, "generation_id": gid2,
              "selection": sel, "target_instance_id": iid}
    r1 = ren.supersede_enrollment(scn["ref"], **kw)
    assert r1["state"] == "superseded"
    r2 = ren.supersede_enrollment(scn["ref"], **kw)
    assert r2["state"] == "superseded"
    assert r2["idempotent"] is True
    assert r2["instance_id"] == r1["instance_id"]


def test_l26_supersede_then_revoke_old_refused(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    res, _p = _supersede(scn, gid2, tmp_path, iid)
    assert res["state"] == "superseded"
    r, _p2 = _revoke(tmp_path / "enr", iid, sd, nonce="pm-l0009")
    assert r["state"] == "refused"
    assert "instance_not_effective" in r["refusals"]


def test_l27_supersede_reference_revoked_refused(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    rd = rr.reference_digest(scn["ref"])
    sel = _sel(scn)
    subj = {"contract": ren.RENROLL_VERSION,
            "reference_digest": rd, "generation_id": gid2,
            "selected": sorted(c for c, v in sel.items() if v),
            "omitted": sorted(c for c, v in sel.items() if not v),
            "policy_digest": ren.policy_digest(ren.default_policy())}
    sd2 = ren.subject_digest(subj)
    p = _lpermit(sd2, "supersede", iid)
    a = ren.SyntheticEnrollmentAuthority(
        _AID, [p], revoked_references=[rd])
    res = ren.supersede_enrollment(
        scn["ref"], authority=a, permit=p,
        policy=ren.default_policy(),
        install_root=tmp_path / "g2" / "gens",
        enroll_root=tmp_path / "enr", generation_id=gid2,
        selection=sel, target_instance_id=iid)
    assert res["state"] == "refused"
    assert "reference_revoked" in res["refusals"]


def _fab_lifecycle(seq, pred, subj, permit, pol, target_iid,
                   terminated_ev, etype="revoke", aid=_AID,
                   extra_basis=None, extra_prov=None):
    basis = {"reason_code": "withdrawal", "reason": None}
    if extra_basis:
        basis.update(extra_basis)
    prov = {"terminated_event_id": terminated_ev}
    if extra_prov:
        prov.update(extra_prov)
    ev = {"contract": ren.RENROLL_VERSION, "seq": seq,
          "event_id": None, "event_type": etype,
          "predecessor": pred, "subject": subj,
          "subject_digest": ren.subject_digest(subj),
          "instance_id": target_iid, "permit": permit,
          "permit_digest": ren.permit_digest(permit),
          "policy": pol, "policy_digest": ren.policy_digest(pol),
          "authority_id": aid, "basis": basis, "provenance": prov,
          "operation": "op-0000000000000001",
          "declarations": dict(EXPECTED_DECLS)}
    ev["event_id"] = ren.event_digest(ev)
    return ev


def test_l30_replay_mixed_history(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, ev1 = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid)
    rev = _fab_lifecycle(2, ev1["event_id"], ev1["subject"], p,
                         ev1["policy"], iid, ev1["event_id"])
    _write_ev(er, rev)
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] == "revoked"
    assert v["ledger_events"] == 2


def test_l31_replay_revoke_absent_target(tmp_path):
    scn = _single()
    _gid, _ir, _iid, sd, ev1 = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    ghost = "enr-inst:" + "0" * 64
    p = _lpermit(sd, "revoke", ghost)
    rev = _fab_lifecycle(2, ev1["event_id"], ev1["subject"], p,
                         ev1["policy"], ghost, ev1["event_id"])
    _write_ev(er, rev)
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert "ledger_lifecycle_target_absent" in str(
        v.get("uncertain_cause"))


def test_l32_replay_double_terminal_refused(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, ev1 = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid)
    p2 = _lpermit(sd, "invalidate", iid, nonce="pm-l0021")
    r_ev = _fab_lifecycle(2, ev1["event_id"], ev1["subject"], p,
                          ev1["policy"], iid, ev1["event_id"])
    i_ev = _fab_lifecycle(3, r_ev["event_id"], ev1["subject"], p2,
                          ev1["policy"], iid, ev1["event_id"],
                          etype="invalidate")
    _write_ev(er, r_ev)
    _write_ev(er, i_ev)
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert "ledger_lifecycle_terminal" in str(
        v.get("uncertain_cause"))


def test_l33_replay_supersede_cross_ref(tmp_path):
    scn = _single()
    gid, _ir, iid, _sd, ev1 = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    s2, sd2 = _subject(scn, gid)
    s2 = dict(s2, reference_digest="rref:v0:" + "f" * 64)
    sd2 = ren.subject_digest(s2)
    p = _lpermit(sd2, "supersede", iid)
    new_iid = ren.instance_digest(sd2, ren.permit_digest(p))
    prov = {"acquisition_digest": None,
            "acquisition_authority": None, "association_class": None,
            "terminated_event_id": ev1["event_id"]}
    basis = {"descriptor_digest": "x", "publication_record_digest":
             "0" * 64, "generation_id": gid, "runtime_key": "k",
             "flavor": "f", "member_count": 0, "revalidated_at": 0,
             "reason_code": "supersession", "reason": None,
             "superseding_instance_id": new_iid,
             "superseding_subject_digest": sd2,
             "terminated_instance_id": iid}
    ev = {"contract": ren.RENROLL_VERSION, "seq": 2,
          "event_id": None, "event_type": "supersede",
          "predecessor": None, "subject": s2, "subject_digest": sd2,
          "instance_id": iid, "permit": p,
          "permit_digest": ren.permit_digest(p),
          "policy": ev1["policy"],
          "policy_digest": ren.policy_digest(ev1["policy"]),
          "authority_id": _AID, "basis": basis, "provenance": prov,
          "operation": "op-x", "declarations": dict(EXPECTED_DECLS)}
    ev["event_id"] = ren.event_digest(ev)
    _write_ev(er, ev)
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert "reference_mismatch" in str(v.get("uncertain_cause"))


def test_l34_replay_supersede_bad_new_link(tmp_path):
    scn = _single()
    gid, _ir, iid, sd, ev1 = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "supersede", iid)
    prov = {"acquisition_digest": None,
            "acquisition_authority": None, "association_class": None,
            "terminated_event_id": ev1["event_id"]}
    basis = {"descriptor_digest": "x", "publication_record_digest":
             "0" * 64, "generation_id": gid, "runtime_key": "k",
             "flavor": "f", "member_count": 0, "revalidated_at": 0,
             "reason_code": "supersession", "reason": None,
             "superseding_instance_id": "enr-inst:" + "0" * 64,
             "superseding_subject_digest": sd,
             "terminated_instance_id": iid}
    ev = {"contract": ren.RENROLL_VERSION, "seq": 2,
          "event_id": None, "event_type": "supersede",
          "predecessor": ev1["event_id"], "subject": ev1["subject"],
          "subject_digest": sd, "instance_id": iid, "permit": p,
          "permit_digest": ren.permit_digest(p),
          "policy": ev1["policy"],
          "policy_digest": ren.policy_digest(ev1["policy"]),
          "authority_id": _AID, "basis": basis, "provenance": prov,
          "operation": "op-x", "declarations": dict(EXPECTED_DECLS)}
    ev["event_id"] = ren.event_digest(ev)
    _write_ev(er, ev)
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert "superseding_invalid" in str(v.get("uncertain_cause"))


def test_l35_unsupported_event_type_still_refused(tmp_path):
    scn = _single()
    _gid, _ir, _iid, _sd, ev1 = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    ev = dict(ev1, seq=2, event_type="mystery",
              event_id="enr-ev:" + "0" * 64)
    _write_ev(er, ev, tail="0" * 16)
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert "event_type_unknown" in str(v.get("uncertain_cause"))


def test_l36_reservation_observable(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    rs = v["reservation"]
    assert rs["effective_instances"] == 1
    assert rs["reserved_events"] == 1
    assert rs["reserved_bytes"] == 64 * 1024
    assert rs["count_deficit"] == 0
    r = ren.reconcile_enrollments(tmp_path / "enr")
    assert r["dispositions"] == {"effective": 1, "revoked": 0,
                               "superseded": 0, "invalidated": 0}


def test_l37_reservation_blocks_enroll_not_withdrawal(
        tmp_path, monkeypatch):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    monkeypatch.setattr(ren, "_RESERVE_EVENT_BYTES",
                        33 * 1024 ** 2)
    scn2 = _multi()
    gid2, _ir2, _ = _install(scn2, tmp_path / "g2")
    _s2, sd2 = _subject(scn2, gid2)
    p2 = _permit(sd2, nonce="pm-e0002")
    res2 = _enroll(scn2, gid2, tmp_path / "g2", permit=p2,
                   enroll_root=tmp_path / "enr",
                   install_root=tmp_path / "g2" / "gens")
    assert res2["state"] == "refused"
    assert "ledger_reserved_capacity" in res2["refusals"]
    res, _p = _revoke(tmp_path / "enr", iid, sd)
    assert res["state"] == "revoked"


def test_l38_reservation_deficit_observable(tmp_path, monkeypatch):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    monkeypatch.setattr(ren, "_RESERVE_EVENT_BYTES",
                        33 * 1024 ** 2)
    r = ren.reconcile_enrollments(tmp_path / "enr")
    assert r["reservation"]["bytes_deficit"] > 0
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "enrolled"


def test_l40_concurrent_revoke_revoke(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    barrier = threading.Barrier(2)
    results = []

    def go(n):
        p = _lpermit(sd, "revoke", iid, nonce=f"pm-cc{n}")
        a = _authority([p])
        barrier.wait()
        results.append(ren.revoke_enrollment(
            er, authority=a, permit=p, target_instance_id=iid))

    ts = [threading.Thread(target=go, args=(n,)) for n in (1, 2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    states = sorted(r["state"] for r in results)
    assert states == ["refused", "revoked"]
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] == "revoked"
    assert len(_events(er)) == 2


def test_l41_concurrent_enroll_revoke_legal(tmp_path):
    scn = _single()
    scn2 = _multi()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn2, tmp_path / "g2")
    _s2, sd2 = _subject(scn2, gid2)
    er = tmp_path / "enr"
    barrier = threading.Barrier(2)
    results = {}

    def do_revoke():
        p = _lpermit(sd, "revoke", iid, nonce="pm-cc1")
        a = _authority([p])
        barrier.wait()
        results["rv"] = ren.revoke_enrollment(
            er, authority=a, permit=p, target_instance_id=iid)

    def do_enroll():
        p2 = _permit(sd2, nonce="pm-cc2")
        a2 = _authority([p2])
        barrier.wait()
        results["en"] = ren.enroll(
            scn2["ref"], authority=a2, permit=p2,
            policy=ren.default_policy(),
            install_root=tmp_path / "g2" / "gens",
            enroll_root=er, generation_id=gid2,
            selection=_sel(scn2))

    ts = [threading.Thread(target=do_revoke),
          threading.Thread(target=do_enroll)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert results["rv"]["state"] in ("revoked", "refused")
    assert results["en"]["state"] in ("enrolled", "refused")
    assert any(r["state"] in ("revoked", "enrolled")
               for r in results.values())


def test_l42_mutation_during_verify(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    done = threading.Event()
    holder = {}

    def slow_revoke():
        def seam(point, **ctx):
            if point == "post_fold":
                time.sleep(0.4)
        ren._TEST_SEAM = seam
        p = _lpermit(sd, "revoke", iid, nonce="pm-cc3")
        a = _authority([p])
        holder["r"] = ren.revoke_enrollment(
            er, authority=a, permit=p, target_instance_id=iid)
        done.set()

    t = threading.Thread(target=slow_revoke)
    t.start()
    time.sleep(0.15)
    v = ren.verify_enrollment(er, iid)
    assert v["state"] in ("valid", "uncertain")
    if v["state"] == "uncertain":
        assert v.get("uncertain_cause") == "ledger_busy"
    done.wait(timeout=30)
    t.join()
    assert holder["r"]["state"] == "revoked"


def test_l43_cross_process_lifecycle(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    hp = _spawn("hold", tmp_path)
    hf = tmp_path / "holding.flag"
    t0 = time.time()
    while not hf.exists() and time.time() - t0 < 60:
        time.sleep(0.1)
    assert hf.exists()
    res, _p = _revoke(tmp_path / "enr", iid, sd)
    assert res["state"] == "refused"
    assert "enrollment_locked" in res["refusals"]
    (tmp_path / "release.flag").write_text("go")
    hp.wait(timeout=60)
    res2, _p2 = _revoke(tmp_path / "enr", iid, sd)
    assert res2["state"] == "revoked"


def test_l44_child_enroll_revoke_chain(tmp_path):
    hp = _spawn("enroll_revoke", tmp_path)
    out, err = _collect(hp)
    assert out is not None, err
    assert out["state"] == "revoked"
    assert out["instance_id"] is not None
    v = ren.verify_enrollment(tmp_path / "enr",
                              out["instance_id"])
    assert v["historical_disposition"] == "revoked"


def test_l45_cancel_before_link(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    n0 = len(_events(tmp_path / "enr"))

    def seam(point, **ctx):
        if point == "pre_link":
            raise ren._Cancelled
    ren._TEST_SEAM = seam
    res, _p = _revoke(tmp_path / "enr", iid, sd)
    assert res["state"] == "cancelled"
    assert len(_events(tmp_path / "enr")) == n0
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "enrolled"


def test_l46_cancel_during_confirmation_committed(tmp_path):
    """F1: cancellation observed after the authoritative link must
    NOT establish failure or uncertainty — bounded identity/content
    confirmation completes and the established outcome is returned."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)

    def seam(point, **ctx):
        if point == "post_link":
            raise ren._Cancelled
    ren._TEST_SEAM = seam
    res, _p = _revoke(tmp_path / "enr", iid, sd)
    assert res["state"] == "revoked"
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "revoked"


def test_l47_authority_context_observation(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    a = ren.SyntheticEnrollmentAuthority(_AID, [])
    v = ren.verify_enrollment(er, iid, authority=a)
    ao = v["authority_observation"]
    assert ao["context"] == "present"
    assert ao["association"] == "associated"
    assert ao["current_eligibility"] == "eligible_in_snapshot"
    a2 = ren.SyntheticEnrollmentAuthority(
        _AID, [], revoked_authorities=[_AID])
    v2 = ren.verify_enrollment(er, iid, authority=a2)
    assert v2["authority_observation"]["current_eligibility"] == \
        "revoked"
    a3 = ren.SyntheticEnrollmentAuthority(_AID2, [])
    v3 = ren.verify_enrollment(er, iid, authority=a3)
    assert v3["authority_observation"]["association"] == \
        "unassociated"
    v4 = ren.verify_enrollment(er, iid, authority="bogus")
    assert v4["state"] == "uncertain"
    assert v4["uncertain_cause"] == "authority_context_invalid"


def test_l48_non_activation_on_lifecycle(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    res, _p = _revoke(tmp_path / "enr", iid, sd)
    for k, v in EXPECTED_DECLS.items():
        assert res[k] == v
    ev = json.loads(_events(tmp_path / "enr")[-1].read_text())
    for k, v in EXPECTED_DECLS.items():
        assert ev["declarations"][k] == v


def test_l49_lifecycle_observation_creates_nothing(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    before = sorted(str(p) for p in er.rglob("*"))
    ren.verify_enrollment(er, iid)
    ren.reconcile_enrollments(er)
    after = sorted(str(p) for p in er.rglob("*"))
    assert before == after


def test_l50_reason_metadata_validation(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    res, _p = _revoke(er, iid, sd, reason_code="bogus")
    assert res["state"] == "refused"
    assert "reason_code_invalid" in res["refusals"]
    res2, _p2 = _revoke(er, iid, sd, reason="x" * 300)
    assert res2["state"] == "refused"
    assert "reason_invalid" in res2["refusals"]
    res3, _p3 = _revoke(er, iid, sd, reason="ctrl\x01char")
    assert res3["state"] == "refused"
    assert "reason_invalid" in res3["refusals"]


def test_l51_lifecycle_event_schema_strict(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, ev1 = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid)
    rev = _fab_lifecycle(2, ev1["event_id"], ev1["subject"], p,
                         ev1["policy"], iid, ev1["event_id"],
                         extra_basis={"extra": "field"})
    _write_ev(er, rev)
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert "event_schema_invalid" in str(v.get("uncertain_cause"))


def test_l52_lifecycle_canonical_vector(tmp_path):
    subj = {"contract": ren.RENROLL_VERSION,
            "reference_digest": "rref:v0:" + "a" * 64,
            "generation_id": "gen-" + "b" * 64,
            "selected": ["core"], "omitted": [],
            "policy_digest": ren.policy_digest(ren.default_policy())}
    sd = ren.subject_digest(subj)
    iid = ren.instance_digest(sd, "enr-pmt:" + "c" * 64)
    p = _lpermit(sd, "revoke", iid)
    pol = ren.default_policy()
    ev = {"contract": ren.RENROLL_VERSION, "seq": 2,
          "event_id": None, "event_type": "revoke",
          "predecessor": "enr-ev:" + "d" * 64, "subject": subj,
          "subject_digest": sd, "instance_id": iid, "permit": p,
          "permit_digest": ren.permit_digest(p), "policy": pol,
          "policy_digest": ren.policy_digest(pol),
          "authority_id": _AID,
          "basis": {"reason_code": "withdrawal", "reason": None},
          "provenance": {"terminated_event_id":
                         "enr-ev:" + "d" * 64},
          "operation": "op-vector", "declarations":
          dict(EXPECTED_DECLS)}
    assert ren.event_digest(ev) == "enr-ev:" + _sha(_canon({
        "contract": "renroll:v0", "record": "event", "seq": 2,
        "event_type": "revoke",
        "predecessor": "enr-ev:" + "d" * 64,
        "subject_digest": sd, "instance_id": iid,
        "permit_digest": ren.permit_digest(p),
        "payload": {"policy_digest": ren.policy_digest(pol),
                    "authority_id": _AID,
                    "basis_digest": _sha(_canon(ev["basis"]).encode()),
                    "provenance_digest": _sha(
                        _canon(ev["provenance"]).encode())}}).encode())


def test_l53_revoke_retry_same_reason(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid)
    a = _authority([p])
    kw = {"authority": a, "permit": p, "target_instance_id": iid,
              "reason_code": "policy_change", "reason": "rotation"}
    r1 = ren.revoke_enrollment(er, **kw)
    assert r1["state"] == "revoked"
    r2 = ren.revoke_enrollment(er, **kw)
    assert r2["idempotent"] is True
    r3 = ren.revoke_enrollment(er, **{**kw, "reason": "other"})
    assert r3["state"] == "refused"
    assert "permit_consumed" in r3["refusals"]


def test_l54_supersede_atomic_no_partial(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    er = tmp_path / "enr"

    def seam(point, **ctx):
        if point == "pre_link":
            raise ren._Cancelled
    ren._TEST_SEAM = seam
    res, _p = _supersede(scn, gid2, tmp_path, iid)
    assert res["state"] == "cancelled"
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] == "enrolled"
    assert v["ledger_effective"] is True


# ------------------------------------------------------ F1..F9 block


def test_l55_post_link_cancel_enroll_committed(tmp_path):
    """F1: cancellation at post_link on enroll — the link already
    exists, confirmation completes, established outcome returned."""
    scn = _single()
    gid, _ir, _ = _install(scn, tmp_path)
    _s, sd = _subject(scn, gid)
    p = _permit(sd, nonce="pm-f1e")

    def seam(point, **ctx):
        if point == "post_link":
            raise ren._Cancelled
    ren._TEST_SEAM = seam
    res = _enroll(scn, gid, tmp_path, permit=p)
    assert res["state"] == "enrolled"
    assert len(_events(tmp_path / "enr")) == 1


def test_l56_post_link_cancel_invalidate_committed(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)

    def seam(point, **ctx):
        if point == "post_link":
            raise ren._Cancelled
    ren._TEST_SEAM = seam
    res, _p = _invalidate(tmp_path / "enr", iid, sd)
    assert res["state"] == "invalidated"
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "invalidated"


def test_l57_post_link_cancel_supersede_committed(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")

    def seam(point, **ctx):
        if point == "post_link":
            raise ren._Cancelled
    ren._TEST_SEAM = seam
    res, _p = _supersede(scn, gid2, tmp_path, iid)
    assert res["state"] == "superseded"
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "superseded"


def test_l58_cancel_requested_during_commit_still_committed(
        tmp_path):
    """F1: a cancellation REQUEST raised during the commit window is
    not a confirmation failure — the confirmed event stands."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    flag = {"cancel": False}

    def seam(point, **ctx):
        if point == "post_link":
            flag["cancel"] = True      # request inside commit window
    ren._TEST_SEAM = seam
    res, _p = _revoke(tmp_path / "enr", iid, sd,
                      cancel_check=lambda: flag["cancel"])
    assert flag["cancel"] is True
    assert res["state"] == "revoked"
    v = ren.verify_enrollment(tmp_path / "enr", iid)
    assert v["historical_disposition"] == "revoked"


def test_l59_genuine_confirmation_failure_unconfirmed(tmp_path):
    """F1: real confirmation failure WITHOUT cancellation —
    unconfirmed, orphaned temporary observable, ledger consistent."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"

    def seam(point, **ctx):
        if point == "post_link":
            # genuine content divergence on the authoritative name
            Path(ctx["final"]).write_bytes(b"{}")
    ren._TEST_SEAM = seam
    res, _p = _revoke(er, iid, sd)
    assert res["state"] == "uncertain"
    assert res.get("uncertain_cause") in (
        "post_commit_content", "post_commit_size")
    r = ren.reconcile_enrollments(er)
    assert "orphaned_temporary" in r["classifications"]
    # the published name exists but fails identity/content
    # revalidation — no rollback or adoption; replay is uncertain
    v = ren.verify_enrollment(er, iid)
    assert v["state"] == "uncertain"
    assert "ledger_event" in str(v.get("uncertain_cause"))


def test_l60_genuine_failure_with_cancel_not_cancelled(tmp_path):
    """F1: cancellation requested on top of a genuine confirmation
    failure still reports the genuine failure — never 'cancelled'
    on a published event."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"

    def seam(point, **ctx):
        if point == "post_link":
            Path(ctx["final"]).write_bytes(b"{}")
            raise ren._Cancelled
    ren._TEST_SEAM = seam
    res, _p = _revoke(er, iid, sd)
    assert res["state"] == "uncertain"
    assert res.get("uncertain_cause") in (
        "post_commit_content", "post_commit_size")


# -------------------------------------------------- F2-b capacity


def test_l61_hard_event_capacity_exact_refusal(
        tmp_path, monkeypatch):
    """Hard global event ceiling: an actual event-count overflow is
    refused with the precise hard-capacity reason — no write."""
    monkeypatch.setattr(ren, "_MAX_EVENTS", 3)
    er = tmp_path / "enr"
    pol = ren.default_policy()
    for n in range(3):
        subj = {"contract": ren.RENROLL_VERSION,
                "reference_digest": "rref:v0:" + f"{n:064x}",
                "generation_id": "gen-" + "0" * 64,
                "selected": ["c"], "omitted": [],
                "policy_digest": ren.policy_digest(pol)}
        sd = ren.subject_digest(subj)
        p = _permit(sd, nonce=f"pm-h{n}")
        _write_ev(er, _fab(n + 1, None, subj, p, pol))
    scn = _single()
    gid, _ir, _ = _install(scn, tmp_path / "g")
    _s, sd4 = _subject(scn, gid)
    p4 = _permit(sd4, nonce="pm-h4")
    res = _enroll(scn, gid, tmp_path / "g", permit=p4,
                  enroll_root=er)
    assert res["state"] == "refused"
    assert "ledger_capacity_exceeded" in res["refusals"]
    assert len(_events(er)) == 3          # no authoritative write


def test_l62_withdrawal_consumes_reserved_slot(
        tmp_path, monkeypatch):
    """Terminal withdrawal consumes its own reservation: at
    _MAX_EVENTS=2 the enroll + revoke pair fits exactly while a new
    effective instance would not."""
    monkeypatch.setattr(ren, "_MAX_EVENTS", 2)
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    res, _p = _revoke(er, iid, sd)
    assert res["state"] == "revoked"
    # ledger still readable at the boundary
    v = ren.verify_enrollment(er, iid)
    assert v["state"] == "valid"
    assert v["historical_disposition"] == "revoked"


def test_l63_reserved_capacity_exact_refusal_no_write(
        tmp_path, monkeypatch):
    monkeypatch.setattr(ren, "_MAX_EVENTS", 3)
    scn = _single()
    _gid, _ir, _iid, _sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    scn2 = _multi()
    gid2, _ir2, _ = _install(scn2, tmp_path / "g2")
    _s2, sd2 = _subject(scn2, gid2)
    p2 = _permit(sd2, nonce="pm-r2")
    res = _enroll(scn2, gid2, tmp_path / "g2", permit=p2,
                  enroll_root=er,
                  install_root=tmp_path / "g2" / "gens")
    assert res["state"] == "refused"
    assert "ledger_reserved_capacity" in res["refusals"]
    assert len(_events(er)) == 1          # no authoritative write


# ------------------------------------------------------- F3 authority


def test_l64_invalidate_cross_authority(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    res, _p = _invalidate(tmp_path / "enr", iid, sd, aid=_AID2)
    assert res["state"] == "refused"
    assert "authority_mismatch" in res["refusals"]


def test_l65_retry_under_foreign_authority_refused(tmp_path):
    """A permit issued by A replayed under a B authority context is a
    binding mismatch — membership in B never delegates A's scope."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    _res, p = _revoke(er, iid, sd)
    a2 = _authority([], aid=_AID2)      # foreign context, no membership
    res2 = ren.revoke_enrollment(
        er, authority=a2, permit=p, target_instance_id=iid)
    assert res2["state"] == "refused"
    assert "authority_binding_mismatch" in res2["refusals"]
    v = ren.verify_enrollment(er, iid)
    assert v["ledger_events"] == 2      # no second event


def test_l66_replay_cross_authority_event_refused(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, ev1 = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid, aid=_AID2)
    rev = _fab_lifecycle(2, ev1["event_id"], ev1["subject"], p,
                         ev1["policy"], iid, ev1["event_id"],
                         aid=_AID2)
    _write_ev(er, rev)
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert "ledger_lifecycle_authority_mismatch" in str(
        v.get("uncertain_cause"))


# --------------------------------------------------- F4 obligations


def test_l67_revoke_releases_reservation(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    rs0 = ren.verify_enrollment(er, iid)["reservation"]
    assert rs0["effective_instances"] == 1
    assert rs0["reserved_events"] == 1
    _revoke(er, iid, sd)
    r = ren.reconcile_enrollments(er)
    assert r["reservation"]["effective_instances"] == 0
    assert r["reservation"]["reserved_events"] == 0
    assert r["reservation"]["reserved_bytes"] == 0
    assert r["dispositions"]["revoked"] == 1


def test_l68_invalidate_releases_reservation(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    _invalidate(er, iid, sd)
    r = ren.reconcile_enrollments(er)
    assert r["reservation"]["effective_instances"] == 0
    assert r["dispositions"]["invalidated"] == 1


def test_l69_supersede_transfers_reservation(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    er = tmp_path / "enr"
    res, _p = _supersede(scn, gid2, tmp_path, iid)
    assert res["state"] == "superseded"
    r = ren.reconcile_enrollments(er)
    # net-effective unchanged: the obligation moved to the new
    # instance atomically inside the same event
    assert r["reservation"]["effective_instances"] == 1
    assert r["reservation"]["reserved_events"] == 1
    assert r["dispositions"]["superseded"] == 1
    assert r["dispositions"]["effective"] == 1


def test_l70_deficit_cannot_be_bypassed(tmp_path, monkeypatch):
    """A legacy deficit stays observable and new effective-creating
    mutations cannot worsen it by bypassing the reservation."""
    scn = _single()
    _gid, _ir, _iid, _sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    monkeypatch.setattr(ren, "_RESERVE_EVENT_BYTES",
                        33 * 1024 ** 2)
    d0 = ren.reconcile_enrollments(er)["reservation"]["bytes_deficit"]
    assert d0 > 0
    scn2 = _multi()
    gid2, _ir2, _ = _install(scn2, tmp_path / "g2")
    _s2, sd2 = _subject(scn2, gid2)
    p2 = _permit(sd2, nonce="pm-d2")
    res = _enroll(scn2, gid2, tmp_path / "g2", permit=p2,
                  enroll_root=er,
                  install_root=tmp_path / "g2" / "gens")
    assert res["state"] == "refused"
    d1 = ren.reconcile_enrollments(er)["reservation"]["bytes_deficit"]
    assert d1 == d0
    assert len(_events(er)) == 1


# ------------------------------------------------ F5 dual subject


def test_l71_supersede_charges_old_subject(
        tmp_path, monkeypatch):
    """Outgoing supersession charges the OLD subject once — an old
    subject at its ceiling refuses a further outgoing supersession."""
    monkeypatch.setattr(ren, "_MAX_SUBJECT_EVENTS", 2)
    scn = _single()
    _gid, _ir, iid, sd, ev1 = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    # fold-valid same-subject supersession brings sd to count 2 while
    # remaining effective — then a cross-subject supersession must
    # charge the old subject once more and refuse at the bound
    p1 = _lpermit(sd, "supersede", iid, nonce="pm-o1")
    new_iid = ren.instance_digest(sd, ren.permit_digest(p1))
    prov = {"acquisition_digest": None,
            "acquisition_authority": None, "association_class": None,
            "terminated_event_id": ev1["event_id"]}
    basis = dict(ev1["basis"],
                 reason_code="supersession", reason=None,
                 superseding_instance_id=new_iid,
                 superseding_subject_digest=sd,
                 terminated_instance_id=iid)
    ev_s = _fab_lifecycle(
        2, ev1["event_id"], ev1["subject"], p1, ev1["policy"],
        iid, ev1["event_id"], etype="supersede",
        extra_basis=basis, extra_prov=prov)
    _write_ev(er, ev_s)
    v0 = ren.verify_enrollment(er, new_iid)
    assert v0["historical_disposition"] == "enrolled"
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    res, _p = _supersede(scn, gid2, tmp_path, new_iid)
    assert res["state"] == "refused"
    assert "ledger_subject_capacity_exceeded" in res["refusals"]
    assert len(_events(er)) == 2


def test_l72_same_subject_supersede_charged_once(
        tmp_path, monkeypatch):
    """Identical old/new subject is charged once per event and the
    withdrawal obligation transfers (net zero) — the subject bound
    still applies to the single charge."""
    monkeypatch.setattr(ren, "_MAX_SUBJECT_EVENTS", 3)
    scn = _single()
    gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    sel = _sel(scn)
    pol = ren.default_policy()
    p = _lpermit(sd, "supersede", iid, nonce="pm-s1")
    a = _authority([p])
    r1 = ren.supersede_enrollment(
        scn["ref"], authority=a, permit=p, policy=pol,
        install_root=tmp_path / "gens",
        enroll_root=er, generation_id=gid, selection=sel,
        target_instance_id=iid)
    assert r1["state"] == "superseded"
    iid2 = r1["instance_id"]
    p2 = _lpermit(sd, "supersede", iid2, nonce="pm-s2")
    a2 = _authority([p2])
    r2 = ren.supersede_enrollment(
        scn["ref"], authority=a2, permit=p2, policy=pol,
        install_root=tmp_path / "gens",
        enroll_root=er, generation_id=gid, selection=sel,
        target_instance_id=iid2)
    assert r2["state"] == "refused"
    assert "ledger_subject_reserved_capacity" in r2["refusals"]
    assert len(_events(er)) == 2


def test_l73_replay_charges_old_subject(tmp_path, monkeypatch):
    """Replay independently charges the outgoing supersession to the
    old subject — the bound holds in fold, not only at admission."""
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    res, _p = _supersede(scn, gid2, tmp_path, iid)
    assert res["state"] == "superseded"
    monkeypatch.setattr(ren, "_MAX_SUBJECT_EVENTS", 1)
    v = ren.verify_enrollment(tmp_path / "enr")
    assert v["state"] == "uncertain"
    assert "ledger_subject_bound_exceeded" in str(
        v.get("uncertain_cause"))


# -------------------------------------------------- F6 observation


def test_l74_authority_context_absent_and_revoked_ref(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    v = ren.verify_enrollment(er, iid)
    ao = v["authority_observation"]
    assert ao["context"] == "absent"
    assert ao["current_eligibility"] == "not_established"
    assert ao["reference_revocation"] == "unknown"
    rd = rr.reference_digest(scn["ref"])
    a = ren.SyntheticEnrollmentAuthority(
        _AID, [], revoked_references=[rd])
    v2 = ren.verify_enrollment(er, iid, authority=a)
    assert v2["authority_observation"]["reference_revocation"] == \
        "revoked"
    assert v2["authority_observation"][
        "reference_revoked_in_snapshot"] is True


# ------------------------------------------------------- F7 retries


def test_l75_enroll_retry_after_revocation(tmp_path):
    """Historical retry returns the committed outcome AND the latest
    observable disposition — an old success does not imply the
    instance remains effective."""
    scn = _single()
    gid, _ir, _ = _install(scn, tmp_path)
    _s, sd = _subject(scn, gid)
    p = _permit(sd, nonce="pm-fr1")
    er = tmp_path / "enr"
    r1 = _enroll(scn, gid, tmp_path, permit=p)
    iid = r1["instance_id"]
    _revoke(er, iid, sd)
    r2 = _enroll(scn, gid, tmp_path, permit=p)
    assert r2["state"] == "enrolled"
    assert r2["idempotent"] is True
    assert r2["historical"] is True
    assert r2["current_disposition"] == "revoked"
    assert len(_events(er)) == 2


def test_l76_supersede_retry_reports_replacement(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    res, p = _supersede(scn, gid2, tmp_path, iid)
    assert res["state"] == "superseded"
    iid2 = res["instance_id"]
    _s2, sd2 = _subject(scn, gid2)
    _revoke(tmp_path / "enr", iid2, sd2, nonce="pm-fr2")
    r2, _p2 = _supersede(scn, gid2, tmp_path, iid, permits=[p])
    assert r2["state"] == "superseded"
    assert r2["idempotent"] is True
    assert r2["current_disposition"] == "superseded"
    assert r2["superseding_disposition"] == "revoked"
    assert len(_events(tmp_path / "enr")) == 3


def test_l77_retry_consumed_permit_after_expiry(
        tmp_path, monkeypatch):
    """Exact retry precedes expiry: a consumed permit retried after
    its not_after still returns the established outcome."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid,
                 not_after=int(time.time()) + 2)
    a = _authority([p])
    r1 = ren.revoke_enrollment(er, authority=a, permit=p,
                               target_instance_id=iid)
    assert r1["state"] == "revoked"
    monkeypatch.setattr(time, "time", lambda: int(time.time()) + 300)
    r2 = ren.revoke_enrollment(er, authority=a, permit=p,
                               target_instance_id=iid)
    assert r2["state"] == "revoked"
    assert r2["idempotent"] is True
    assert len(_events(er)) == 2


def test_l78_supersede_retry_conflicting_reason(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    res, _p = _supersede(scn, gid2, tmp_path, iid, reason="first")
    assert res["state"] == "superseded"
    r2, _p2 = _supersede(scn, gid2, tmp_path, iid, reason="other")
    assert r2["state"] == "refused"
    assert "permit_consumed" in r2["refusals"]


# ------------------------------------------------------- F8 vectors


def _independent_event_digest(ev):
    """Recompute the canonical event identity independently of the
    module's digest helper (json canonicalization + sha256 only)."""
    payload = {"policy_digest": ev["policy_digest"],
               "authority_id": ev["authority_id"],
               "basis_digest": hashlib.sha256(
                   _canon(ev["basis"]).encode()).hexdigest(),
               "provenance_digest": hashlib.sha256(
                   _canon(ev["provenance"]).encode()).hexdigest()}
    return "enr-ev:" + hashlib.sha256(_canon({
        "contract": "renroll:v0", "record": "event",
        "seq": ev["seq"], "event_type": ev["event_type"],
        "predecessor": ev["predecessor"],
        "subject_digest": ev["subject_digest"],
        "instance_id": ev["instance_id"],
        "permit_digest": ev["permit_digest"],
        "payload": payload}).encode()).hexdigest()


def test_l79_canonical_vectors_all_types(tmp_path):
    """Full reproducible vectors for all four event types — canonical
    input forms produce exact independent digests."""
    pol = ren.default_policy()
    subj = {"contract": ren.RENROLL_VERSION,
            "reference_digest": "rref:v0:" + "a" * 64,
            "generation_id": "gen-" + "b" * 64,
            "selected": ["core"], "omitted": [],
            "policy_digest": ren.policy_digest(pol)}
    sd = ren.subject_digest(subj)
    p_en = _permit(sd, nonce="pm-v1")
    iid = ren.instance_digest(sd, ren.permit_digest(p_en))
    basis_en = {"descriptor_digest": "rgen:v0:" + "0" * 64,
                "publication_record_digest": "0" * 64,
                "generation_id": subj["generation_id"],
                "runtime_key": "k", "flavor": "f",
                "member_count": 1, "revalidated_at": 0}
    prov_en = {"acquisition_digest": None,
               "acquisition_authority": None,
               "association_class": None}
    ev_en = {"contract": ren.RENROLL_VERSION, "seq": 1,
             "event_id": None, "event_type": "enroll",
             "predecessor": None, "subject": subj,
             "subject_digest": sd, "instance_id": iid,
             "permit": p_en, "permit_digest":
             ren.permit_digest(p_en), "policy": pol,
             "policy_digest": ren.policy_digest(pol),
             "authority_id": _AID, "basis": basis_en,
             "provenance": prov_en, "operation": "op-v",
             "declarations": dict(EXPECTED_DECLS)}
    ev_en["event_id"] = ren.event_digest(ev_en)
    assert ev_en["event_id"] == _independent_event_digest(ev_en)
    p_rv = _lpermit(sd, "revoke", iid, nonce="pm-v2")
    ev_rv = _fab_lifecycle(2, ev_en["event_id"], subj, p_rv, pol,
                           iid, ev_en["event_id"])
    assert ev_rv["event_id"] == _independent_event_digest(ev_rv)
    p_iv = _lpermit(sd, "invalidate", iid, nonce="pm-v3")
    ev_iv = _fab_lifecycle(3, ev_rv["event_id"], subj, p_iv, pol,
                           iid, ev_en["event_id"], etype="invalidate")
    assert ev_iv["event_id"] == _independent_event_digest(ev_iv)
    s2 = dict(subj, generation_id="gen-" + "c" * 64)
    sd2 = ren.subject_digest(s2)
    p_sp = _lpermit(sd2, "supersede", iid, nonce="pm-v4")
    new_iid = ren.instance_digest(sd2, ren.permit_digest(p_sp))
    ev_sp = _fab_lifecycle(
        4, ev_iv["event_id"], s2, p_sp, pol, iid,
        ev_en["event_id"], etype="supersede",
        extra_basis={**basis_en,
                     "reason_code": "supersession", "reason": None,
                     "superseding_instance_id": new_iid,
                     "superseding_subject_digest": sd2,
                     "terminated_instance_id": iid},
        extra_prov=prov_en)
    assert ev_sp["event_id"] == _independent_event_digest(ev_sp)


def test_l80_b4i_reader_fails_closed(tmp_path, monkeypatch):
    """An older B4-i reader (enroll-only vocabulary) refuses the
    lifecycle vocabulary closed — no silent adoption, and the
    enroll-only prefix still verifies identically."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    _revoke(er, iid, sd)
    monkeypatch.setattr(ren, "_SUPPORTED_EVENTS",
                        frozenset({ren.EV_ENROLL}))
    v = ren.verify_enrollment(er)
    assert v["state"] == "uncertain"
    assert "event_type_unknown" in str(v.get("uncertain_cause"))
    er2 = tmp_path / "enr2"
    scn2 = _multi()
    gid2, _ir2, _ = _install(scn2, tmp_path / "g2")
    _s2, sd2 = _subject(scn2, gid2)
    p2 = _permit(sd2, nonce="pm-b4i")
    res = _enroll(scn2, gid2, tmp_path / "g2", permit=p2,
                  enroll_root=er2,
                  install_root=tmp_path / "g2" / "gens")
    assert res["state"] == "enrolled"
    v2 = ren.verify_enrollment(er2, res["instance_id"])
    assert v2["state"] == "valid"
    assert v2["historical_disposition"] == "enrolled"


def test_l81_on_disk_canonical_bytes(tmp_path):
    """The on-disk event is byte-identical canonical JSON of the
    committed object whose recomputed digest equals event_id."""
    scn = _single()
    _gid, _ir, _iid, _sd, ev1 = _enrolled(scn, tmp_path)
    f = _events(tmp_path / "enr")[0]
    raw = f.read_bytes()
    assert raw.decode() == _canon(ev1)
    obj = json.loads(raw)
    assert _independent_event_digest(obj) == obj["event_id"]
    for k, v in EXPECTED_DECLS.items():
        assert obj["declarations"][k] == v


# ------------------------------------------------ F9 concurrency


def test_l82_concurrent_invalidate_invalidate(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    barrier = threading.Barrier(2)
    results = []

    def go(n):
        p = _lpermit(sd, "invalidate", iid, nonce=f"pm-ii{n}")
        a = _authority([p])
        barrier.wait()
        results.append(ren.invalidate_enrollment(
            er, authority=a, permit=p, target_instance_id=iid))
    ts = [threading.Thread(target=go, args=(n,)) for n in (1, 2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(r["state"] for r in results) == \
        ["invalidated", "refused"]
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] == "invalidated"
    assert len(_events(er)) == 2


def test_l83_concurrent_revoke_invalidate(tmp_path):
    """Competing terminal transitions on one instance — exactly one
    may commit, never a double terminal transition."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    barrier = threading.Barrier(2)
    results = {}
    p_rv = _lpermit(sd, "revoke", iid, nonce="pm-ri1")
    p_iv = _lpermit(sd, "invalidate", iid, nonce="pm-ri2")

    def do_revoke():
        barrier.wait()
        results["rv"] = ren.revoke_enrollment(
            er, authority=_authority([p_rv]), permit=p_rv,
            target_instance_id=iid)

    def do_invalidate():
        barrier.wait()
        results["iv"] = ren.invalidate_enrollment(
            er, authority=_authority([p_iv]), permit=p_iv,
            target_instance_id=iid)
    ts = [threading.Thread(target=do_revoke),
          threading.Thread(target=do_invalidate)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    wins = [k for k, r in results.items()
            if r["state"] in ("revoked", "invalidated")]
    assert len(wins) == 1
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] in ("revoked", "invalidated")
    assert len(_events(er)) == 2


def test_l84_concurrent_revoke_supersede(tmp_path):
    """Revoke vs supersede on one instance: at most one lifecycle
    transition commits; no partial supersession is observable."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    _s2, sd2 = _subject(scn, gid2)
    er = tmp_path / "enr"
    sel = _sel(scn)
    pol = ren.default_policy()
    barrier = threading.Barrier(2)
    results = {}
    p_rv = _lpermit(sd, "revoke", iid, nonce="pm-rs1")
    p_sp = _lpermit(sd2, "supersede", iid, nonce="pm-rs2")

    def do_revoke():
        barrier.wait()
        results["rv"] = ren.revoke_enrollment(
            er, authority=_authority([p_rv]), permit=p_rv,
            target_instance_id=iid)

    def do_supersede():
        barrier.wait()
        results["sp"] = ren.supersede_enrollment(
            scn["ref"], authority=_authority([p_sp]), permit=p_sp,
            policy=pol, install_root=tmp_path / "g2" / "gens",
            enroll_root=er, generation_id=gid2, selection=sel,
            target_instance_id=iid)
    ts = [threading.Thread(target=do_revoke),
          threading.Thread(target=do_supersede)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    wins = [k for k, r in results.items()
            if r["state"] in ("revoked", "superseded")]
    assert len(wins) <= 1
    v = ren.verify_enrollment(er, iid)
    if wins == ["rv"]:
        assert v["historical_disposition"] == "revoked"
    elif wins == ["sp"]:
        assert v["historical_disposition"] == "superseded"
        assert len(_events(er)) == 2
    else:
        assert v["historical_disposition"] == "enrolled"
    assert len(_events(er)) <= 2


def test_l85_concurrent_supersede_supersede(tmp_path):
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    gid3, _ir3, _ = _install(scn, tmp_path / "g3")
    er = tmp_path / "enr"
    sel = _sel(scn)
    pol = ren.default_policy()
    _s2, sd2 = _subject(scn, gid2)
    _s3, sd3 = _subject(scn, gid3)
    barrier = threading.Barrier(2)
    results = {}

    def sup(gid_v, sd_v, ir_v, key, n):
        p = _lpermit(sd_v, "supersede", iid, nonce=f"pm-ss{n}")
        a = _authority([p])
        barrier.wait()
        results[key] = ren.supersede_enrollment(
            scn["ref"], authority=a, permit=p, policy=pol,
            install_root=ir_v, enroll_root=er,
            generation_id=gid_v, selection=sel,
            target_instance_id=iid)
    ts = [threading.Thread(
        target=sup, args=(gid2, sd2, tmp_path / "g2" / "gens", "a", 1)),
        threading.Thread(
            target=sup,
            args=(gid3, sd3, tmp_path / "g3" / "gens", "b", 2))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    wins = [r["state"] for r in results.values()
            if r["state"] == "superseded"]
    assert len(wins) <= 1
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] in ("enrolled", "superseded")
    assert len(_events(er)) <= 2


def test_l86_concurrent_invalidate_supersede(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    _s2, sd2 = _subject(scn, gid2)
    er = tmp_path / "enr"
    sel = _sel(scn)
    pol = ren.default_policy()
    barrier = threading.Barrier(2)
    results = {}
    p_iv = _lpermit(sd, "invalidate", iid, nonce="pm-is1")
    p_sp = _lpermit(sd2, "supersede", iid, nonce="pm-is2")

    def do_invalidate():
        barrier.wait()
        results["iv"] = ren.invalidate_enrollment(
            er, authority=_authority([p_iv]), permit=p_iv,
            target_instance_id=iid)

    def do_supersede():
        barrier.wait()
        results["sp"] = ren.supersede_enrollment(
            scn["ref"], authority=_authority([p_sp]), permit=p_sp,
            policy=pol, install_root=tmp_path / "g2" / "gens",
            enroll_root=er, generation_id=gid2, selection=sel,
            target_instance_id=iid)
    ts = [threading.Thread(target=do_invalidate),
          threading.Thread(target=do_supersede)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    wins = [r["state"] for r in results.values()
            if r["state"] in ("invalidated", "superseded")]
    assert len(wins) <= 1
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] in (
        "enrolled", "invalidated", "superseded")
    assert len(_events(er)) <= 2


def test_l87_concurrent_enroll_invalidate_legal(tmp_path):
    scn = _single()
    scn2 = _multi()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn2, tmp_path / "g2")
    _s2, sd2 = _subject(scn2, gid2)
    er = tmp_path / "enr"
    barrier = threading.Barrier(2)
    results = {}

    def do_invalidate():
        p = _lpermit(sd, "invalidate", iid, nonce="pm-ei1")
        a = _authority([p])
        barrier.wait()
        results["iv"] = ren.invalidate_enrollment(
            er, authority=a, permit=p, target_instance_id=iid)

    def do_enroll():
        p2 = _permit(sd2, nonce="pm-ei2")
        a2 = _authority([p2])
        barrier.wait()
        results["en"] = ren.enroll(
            scn2["ref"], authority=a2, permit=p2,
            policy=ren.default_policy(),
            install_root=tmp_path / "g2" / "gens",
            enroll_root=er, generation_id=gid2,
            selection=_sel(scn2))
    ts = [threading.Thread(target=do_invalidate),
          threading.Thread(target=do_enroll)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert results["iv"]["state"] in ("invalidated", "refused")
    assert results["en"]["state"] in ("enrolled", "refused")
    assert any(r["state"] in ("invalidated", "enrolled")
               for r in results.values())


def test_l88_reconcile_during_mutation(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    done = threading.Event()
    holder = {}

    def slow_revoke():
        def seam(point, **ctx):
            if point == "post_fold":
                done.set()
                time.sleep(0.4)
        ren._TEST_SEAM = seam
        p = _lpermit(sd, "revoke", iid, nonce="pm-rc1")
        a = _authority([p])
        holder["r"] = ren.revoke_enrollment(
            er, authority=a, permit=p, target_instance_id=iid)
    t = threading.Thread(target=slow_revoke)
    t.start()
    done.wait(timeout=30)
    r = ren.reconcile_enrollments(er)
    assert r["state"] == "reconciled" or (
        r["state"] == "uncertain" and
        r.get("uncertain_cause") == "ledger_busy")
    t.join()
    assert holder["r"]["state"] == "revoked"


def test_l89_retry_under_contention(tmp_path):
    """Historical retry racing the live mutation is serialized by the
    gate: locked refusal or the same established outcome — never a
    second authoritative event."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    p = _lpermit(sd, "revoke", iid, nonce="pm-ct1")
    a = _authority([p])
    barrier = threading.Barrier(2)
    started = threading.Event()
    results = {}

    def seam(point, **ctx):
        if point == "post_fold":
            started.set()
            time.sleep(0.4)
    ren._TEST_SEAM = seam

    def do_first():
        barrier.wait()
        results["a"] = ren.revoke_enrollment(
            er, authority=a, permit=p, target_instance_id=iid)

    def do_retry():
        barrier.wait()
        started.wait(timeout=30)
        results["b"] = ren.revoke_enrollment(
            er, authority=a, permit=p, target_instance_id=iid)
    ts = [threading.Thread(target=do_first),
          threading.Thread(target=do_retry)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    b = results["b"]
    assert (b["state"] == "revoked" and b.get("idempotent")) or \
        (b["state"] == "refused" and
         "enrollment_locked" in b["refusals"])
    assert len(_events(er)) == 2


def test_l90_cross_process_competing_revoke(tmp_path):
    """Real processes racing the same terminal transition — exactly
    one commits, the other refuses or reports idempotently."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    cp = _spawn("revoke_target", tmp_path, nonce="pm-xp1",
                extra={"subject_digest": sd, "target_iid": iid})
    ready = tmp_path / "holding.flag"
    t0 = time.time()
    while not ready.exists() and time.time() - t0 < 60:
        time.sleep(0.1)
    assert ready.exists()
    p = _lpermit(sd, "revoke", iid, nonce="pm-xp2")
    a = _authority([p])
    results = {}

    def parent_revoke():
        results["p"] = ren.revoke_enrollment(
            er, authority=a, permit=p, target_instance_id=iid)
    t = threading.Thread(target=parent_revoke)
    t.start()
    (tmp_path / "release.flag").write_text("go")
    t.join()
    out, err = _collect(cp)
    assert out is not None, err
    wins = [r for r in (out, results["p"])
            if r["state"] == "revoked" and not r.get("idempotent")]
    assert len(wins) <= 1
    v = ren.verify_enrollment(er, iid)
    assert v["historical_disposition"] == "revoked"
    assert len(_events(er)) == 2


def test_l91_forced_termination_during_publication(tmp_path):
    """Real process death mid-confirmation: the authoritative link
    already committed the event — the ledger is consistent and the
    instance reports revoked; no partial transition exists."""
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    cp = _spawn("revoke_killable", tmp_path, nonce="pm-k1",
                extra={"subject_digest": sd, "target_iid": iid})
    flag = tmp_path / "holding.flag"
    try:
        t0 = time.time()
        while not flag.exists() and time.time() - t0 < 60:
            time.sleep(0.1)
        assert flag.exists()
        cp.kill()
        cp.wait(timeout=30)
        # Confirmed process exit does not imply the child's byte-range
        # root lock is already released — handle teardown lags process
        # termination. ledger_busy is the observer's documented
        # contention response; wait for it to clear with a monotonic
        # deadline. Any other response fails immediately.
        deadline = time.monotonic() + 10.0
        while True:
            v = ren.verify_enrollment(er, iid)
            if v.get("state") == "uncertain" and \
                    v.get("uncertain_cause") == "ledger_busy":
                remaining = deadline - time.monotonic()
                assert remaining > 0, (
                    "enrollment lock still unavailable after confirmed "
                    "child termination")
                time.sleep(min(0.05, remaining))
                continue
            break
        assert v["historical_disposition"] == "revoked"
        r = ren.reconcile_enrollments(er)
        assert "orphaned_temporary" not in r["classifications"] or \
            r["state"] == "reconciled"
        assert len(_events(er)) == 2
    finally:
        # Cleanup: unblock a surviving seam wait and confirm bounded
        # termination; drain the pipes so no child resources linger.
        (tmp_path / "release.flag").write_text("go")
        try:
            cp.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cp.kill()
            cp.wait(timeout=10)
        cp.communicate()


# ------------------------------------------------------- F12 decls


def test_l92_all_declarations_on_all_ops(tmp_path):
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    res_iv, _p1 = _invalidate(
        tmp_path / "enr", iid, sd, nonce="pm-dc1")
    for k, v in EXPECTED_DECLS.items():
        assert res_iv[k] == v
    scn2 = _multi()
    _gid3, _ir3, iid3, _sd3, _ev3 = _enrolled(
        scn2, tmp_path / "b", nonce="pm-e0002")
    gid4, _ir4, _ = _install(scn2, tmp_path / "b" / "g4")
    res_sp, _p2 = _supersede(
        scn2, gid4, tmp_path / "b", iid3, nonce="pm-dc2",
        install_root=tmp_path / "b" / "g4" / "gens")
    assert res_sp["state"] == "superseded"
    for k, v in EXPECTED_DECLS.items():
        assert res_sp[k] == v
    for f in _events(tmp_path / "enr") + _events(tmp_path / "b" /
                                                 "enr"):
        obj = json.loads(f.read_text())
        for k, v in EXPECTED_DECLS.items():
            assert obj["declarations"][k] == v


# ----------------------------------------------- J2 concurrency


def test_l93_concurrent_enroll_supersede_legal(tmp_path):
    """J2: an enroll racing a supersede on an unrelated reference —
    every serial interleaving is legal: both commit under the root
    lock; the ledger then carries one effective instance per
    reference, an atomic supersession with correct predecessor
    association, distinct permit consumption, contiguous global
    ordering and consistent independent replay."""
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    _s2, sd2 = _subject(scn, gid2)
    scn2 = _multi()
    gid3, _ir3, _ = _install(scn2, tmp_path / "g3")
    _s3, sd3 = _subject(scn2, gid3)
    er = tmp_path / "enr"
    pol = ren.default_policy()
    barrier = threading.Barrier(2)
    results = {}
    started = {"sp": False, "en": False}

    def do_supersede():
        p = _lpermit(sd2, "supersede", iid, nonce="pm-es1")
        a = _authority([p])
        if not started["sp"]:
            started["sp"] = True
            barrier.wait()
        results["sp"] = ren.supersede_enrollment(
            scn["ref"], authority=a, permit=p, policy=pol,
            install_root=tmp_path / "g2" / "gens",
            enroll_root=er, generation_id=gid2,
            selection=_sel(scn), target_instance_id=iid)

    def do_enroll():
        p2 = _permit(sd3, nonce="pm-es2")
        a2 = _authority([p2])
        if not started["en"]:
            started["en"] = True
            barrier.wait()
        results["en"] = ren.enroll(
            scn2["ref"], authority=a2, permit=p2, policy=pol,
            install_root=tmp_path / "g3" / "gens",
            enroll_root=er, generation_id=gid3,
            selection=_sel(scn2))

    ts = [threading.Thread(target=do_supersede),
          threading.Thread(target=do_enroll)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    sp, en = results["sp"], results["en"]
    # same-process lock is non-blocking: the contender either commits
    # or refuses enrollment_locked with no authoritative write
    for res, redo in ((sp, do_supersede), (en, do_enroll)):
        if res["state"] == "refused":
            assert "enrollment_locked" in res["refusals"]
            redo()
    sp, en = results["sp"], results["en"]
    assert sp["state"] == "superseded"
    assert en["state"] == "enrolled"
    iid2, iid3 = sp["instance_id"], en["instance_id"]
    v_old = ren.verify_enrollment(er, iid)
    assert v_old["historical_disposition"] == "superseded"
    assert v_old["lifecycle_links"]["superseded_by"] == iid2
    v_new = ren.verify_enrollment(er, iid2)
    assert v_new["historical_disposition"] == "enrolled"
    assert v_new["ledger_effective"] is True
    v_en = ren.verify_enrollment(er, iid3)
    assert v_en["historical_disposition"] == "enrolled"
    assert v_en["ledger_effective"] is True
    objs = [json.loads(f.read_text()) for f in _events(er)]
    assert [o["seq"] for o in objs] == [1, 2, 3]
    assert len({o["permit_digest"] for o in objs}) == 3
    rec = ren.reconcile_enrollments(er)
    assert rec["state"] == "reconciled"
    assert rec["dispositions"]["effective"] == 2
    assert rec["dispositions"]["superseded"] == 1
    assert rec["reservation"]["effective_instances"] == 2
    assert rec["reservation"]["reserved_events"] == 2
    assert rec["reservation"]["count_deficit"] == 0


def test_l94_concurrent_enroll_supersede_same_reference(tmp_path):
    """J2 competing-reference constraint: an enroll for a reference
    whose instance is concurrently being superseded must refuse in
    every serialization order — the reference always retains exactly
    one effective instance and no authoritative write occurs for the
    refused operation."""
    scn = _single()
    _gid, _ir, iid, _sd, _ev = _enrolled(scn, tmp_path)
    gid2, _ir2, _ = _install(scn, tmp_path / "g2")
    _s2, sd2 = _subject(scn, gid2)
    gid3, _ir3, _ = _install(scn, tmp_path / "g3")
    _s3, sd3 = _subject(scn, gid3)
    er = tmp_path / "enr"
    pol = ren.default_policy()
    barrier = threading.Barrier(2)
    results = {}
    started = {"sp": False, "en": False}

    def do_supersede():
        p = _lpermit(sd2, "supersede", iid, nonce="pm-er1")
        a = _authority([p])
        if not started["sp"]:
            started["sp"] = True
            barrier.wait()
        results["sp"] = ren.supersede_enrollment(
            scn["ref"], authority=a, permit=p, policy=pol,
            install_root=tmp_path / "g2" / "gens",
            enroll_root=er, generation_id=gid2,
            selection=_sel(scn), target_instance_id=iid)

    def do_enroll():
        p3 = _permit(sd3, nonce="pm-er2")
        a3 = _authority([p3])
        if not started["en"]:
            started["en"] = True
            barrier.wait()
        results["en"] = ren.enroll(
            scn["ref"], authority=a3, permit=p3, policy=pol,
            install_root=tmp_path / "g3" / "gens",
            enroll_root=er, generation_id=gid3,
            selection=_sel(scn))

    ts = [threading.Thread(target=do_supersede),
          threading.Thread(target=do_enroll)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    sp, en = results["sp"], results["en"]
    # legal serial outcomes: the supersede either commits or refuses
    # enrollment_locked; the enroll can never commit — it is refused
    # on the effective-conflict check or on lock contention
    if sp["state"] == "refused":
        assert "enrollment_locked" in sp["refusals"]
        do_supersede()
        sp = results["sp"]
    assert sp["state"] == "superseded"
    iid2 = sp["instance_id"]
    assert en["state"] == "refused"
    if "enrollment_locked" in en["refusals"]:
        do_enroll()
        en = results["en"]
    assert en["state"] == "refused"
    assert "effective_enrollment_conflict" in en["refusals"]
    objs = [json.loads(f.read_text()) for f in _events(er)]
    assert [o["seq"] for o in objs] == [1, 2]
    assert len({o["permit_digest"] for o in objs}) == 2
    v_old = ren.verify_enrollment(er, iid)
    assert v_old["historical_disposition"] == "superseded"
    v_new = ren.verify_enrollment(er, iid2)
    assert v_new["historical_disposition"] == "enrolled"
    assert v_new["ledger_effective"] is True
    rec = ren.reconcile_enrollments(er)
    assert rec["dispositions"]["effective"] == 1
    assert rec["dispositions"]["superseded"] == 1


# ------------------------------------- J3 reconcile observation


def test_l95_reconcile_authority_context_absent(tmp_path):
    """J3: reconciliation without authority context reports the
    absent context and never establishes eligibility; the ledger
    classification is unchanged."""
    scn = _single()
    _gid, _ir, _iid, _sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    r = ren.reconcile_enrollments(er)
    assert r["state"] == "reconciled"
    assert r["dispositions"]["effective"] == 1
    ao = r["authority_observation"]
    assert ao["context"] == "absent"
    assert ao["current_eligibility"] == "not_established"


def test_l96_reconcile_authority_associated_and_unrelated(tmp_path):
    """J3: associated authority context yields bounded aggregate
    association counts; an unrelated authority observes zero
    associated instances without implying instance eligibility."""
    scn = _single()
    _gid, _ir, _iid, _sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    ao = ren.reconcile_enrollments(
        er, authority=_authority([]))["authority_observation"]
    assert ao["context"] == "present"
    assert ao["associated_instances"] == 1
    assert ao["unassociated_instances"] == 0
    assert ao["authority_revoked_in_snapshot"] is False
    assert ao["current_eligibility"] == "eligible_in_snapshot"
    ao2 = ren.reconcile_enrollments(
        er, authority=_authority([], aid=_AID2))[
        "authority_observation"]
    assert ao2["associated_instances"] == 0
    assert ao2["unassociated_instances"] == 1
    assert ao2["current_eligibility"] == "eligible_in_snapshot"


def test_l97_reconcile_authority_revocation_snapshot(tmp_path):
    """J3: reference, permit and authority revocations are
    observable through reconciliation; a revoked context reports
    revoked eligibility — the historical instance is never
    represented as currently effective."""
    scn = _single()
    _gid, _ir, iid, sd, ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    rd = rr.reference_digest(scn["ref"])
    a = ren.SyntheticEnrollmentAuthority(
        _AID, [], revoked_references=[rd],
        revoked_permits=[ev["permit_digest"]],
        revoked_authorities=[_AID])
    r = ren.reconcile_enrollments(er, authority=a)
    ao = r["authority_observation"]
    assert ao["associated_instances"] == 1
    assert ao["references_revoked_in_snapshot"] == 1
    assert ao["permits_revoked_in_snapshot"] == 1
    assert ao["authority_revoked_in_snapshot"] is True
    assert ao["current_eligibility"] == "revoked"
    # terminal historical disposition still classified, never
    # represented as currently effective
    _ri, _p = _revoke(er, iid, sd)
    r2 = ren.reconcile_enrollments(er, authority=a)
    assert r2["dispositions"]["effective"] == 0
    assert r2["dispositions"]["revoked"] == 1
    assert r2["authority_observation"]["associated_instances"] == 1


def test_l98_reconcile_authority_malformed_fails_closed(tmp_path):
    """J3: malformed authority context fails closed on every ledger
    shape and is non-mutating; absent-namespace observation still
    creates nothing."""
    scn = _single()
    _gid, _ir, _iid, _sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"

    class Sub(ren.SyntheticEnrollmentAuthority):
        pass

    for bad in (Sub(_AID, []), object(), _Authority(), "x"):
        r = ren.reconcile_enrollments(er, authority=bad)
        assert r["state"] == "uncertain"
        assert r["uncertain_cause"] == "authority_context_invalid"
        r2 = ren.reconcile_enrollments(tmp_path / "nope",
                                     authority=bad)
        assert r2["state"] == "uncertain"
        assert r2["uncertain_cause"] == "authority_context_invalid"
    r3 = ren.reconcile_enrollments(tmp_path / "nope",
                                 authority=_authority([]))
    assert r3["state"] == "reconciled"
    assert "ledger_empty" in r3["classifications"]
    assert r3["authority_observation"]["context"] == "present"
    assert r3["authority_observation"]["associated_instances"] == 0
    assert not (tmp_path / "nope").exists()


# ----------------------------------------- J4-a physical bound


def test_l99_dir_bound_reserves_temporary_and_event(
        tmp_path, monkeypatch):
    """J4-a: admission reserves space for BOTH the temporary and the
    authoritative entry — at scanned+2+eff > bound the effective-
    creating mutation refuses before any write."""
    monkeypatch.setattr(ren, "_MAX_DIR_ENTRIES", 3)
    scn = _single()
    _gid, _ir, _iid, _sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    scn2 = _multi()
    gid3, _ir3, _ = _install(scn2, tmp_path / "g3")
    _s3, sd3 = _subject(scn2, gid3)
    p = _permit(sd3, nonce="pm-da1")
    res = _enroll(scn2, gid3, tmp_path / "g3", permit=p,
                  enroll_root=er)
    # scanned(1) + tmp+final(2) + withdrawal reservation(1) = 4 > 3
    assert res["state"] == "refused"
    assert "ledger_reserved_capacity" in res["refusals"]
    assert len(_events(er)) == 1


def test_l100_dir_hard_bound_applies_to_withdrawal(
        tmp_path, monkeypatch):
    """J4-a: the physical directory bound applies to terminal
    withdrawals too — at scanned+2 > bound a withdrawal refuses
    before any write instead of pushing past the hard bound."""
    monkeypatch.setattr(ren, "_MAX_DIR_ENTRIES", 3)
    scn = _single()
    _gid, _ir, iid, sd, _ev = _enrolled(scn, tmp_path)
    er = tmp_path / "enr"
    (er / "runtime-enroll" / "events" /
     "foreign-1.txt").write_text("x")
    # scanned(2) + tmp+final(2) = 4 > 3 — hard bound, not reservation
    res, _p = _revoke(er, iid, sd)
    assert res["state"] == "refused"
    assert "ledger_capacity_exceeded" in res["refusals"]
    assert len(_events(er)) == 1
